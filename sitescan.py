from __future__ import annotations

import hashlib
import html
from collections import deque
import ipaddress
import json
import math
import re
import time
import urllib.parse
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable

from providers import fetch_public_document, normalize_space, public_fetch_error_code, strip_html


SAMPLE_DEFAULT_MAX_PAGES = 10
SAMPLE_DEFAULT_MAX_REQUESTS = 24
SAMPLE_DEFAULT_MAX_SECONDS = 60
FULL_DEFAULT_MAX_REQUESTS = 20_000
FULL_DEFAULT_MAX_SECONDS = 3_600
HARD_MAX_REQUESTS = 200_000
HARD_MAX_SECONDS = 86_400
MAX_FRONTIER_URLS = 250_000
MAX_LINKS_PER_PAGE = 5_000
MAX_LINK_GRAPH_EDGES = 20_000
MAX_XML_CHARS = 50 * 1024 * 1024
MAX_HTML_CHARS = 2 * 1024 * 1024
HTML_FETCH_MAX_BYTES = 2 * 1024 * 1024
CONTENT_EVIDENCE_MAX_PARAGRAPHS = 8
CONTENT_EVIDENCE_MAX_SECTIONS = 8
CONTENT_EVIDENCE_MAX_TABLES = 6
CONTENT_EVIDENCE_MAX_SOURCES = 8
CONTENT_EVIDENCE_MAX_DATES = 6
SITEMAP_FETCH_MAX_BYTES = 50 * 1024 * 1024
ROBOTS_FETCH_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_PAGES = SAMPLE_DEFAULT_MAX_PAGES
DEFAULT_MAX_REQUESTS = SAMPLE_DEFAULT_MAX_REQUESTS
DEFAULT_MAX_SECONDS = SAMPLE_DEFAULT_MAX_SECONDS
USER_AGENT = "OrreryMVP"
RAW_HTML_SCOPE_WARNING = "Raw public HTML only; JavaScript was not rendered or executed."
SKIP_PATH_RE = re.compile(
    r"/(?:logout|log-out|signout|sign-out|cart|checkout|basket|wp-login|admin|account|login|register)(?:/|$)",
    re.I,
)
ASSET_EXTENSIONS = {
    ".7z",
    ".avi",
    ".css",
    ".csv",
    ".doc",
    ".docx",
    ".gif",
    ".gz",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".json",
    ".mp3",
    ".mp4",
    ".pdf",
    ".png",
    ".rar",
    ".svg",
    ".tar",
    ".webp",
    ".xls",
    ".xlsx",
    ".xml",
    ".zip",
}


class ScanStopped(Exception):
    def __init__(self, reason: str, status: str = "partial") -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


@dataclass
class RobotsRules:
    allowed: bool
    disallow: list[tuple[str, str]] | list[str]
    rules: list[tuple[str, str]]
    sitemaps: list[str]
    status: str
    warning: str | None = None
    error_code: str | None = None


@dataclass
class RobotsGroup:
    agents: list[str]
    rules: list[tuple[str, str]]


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id(prefix: str) -> str:
    return f"{prefix}_{hashlib.sha256(f'{prefix}:{time.time_ns()}'.encode()).hexdigest()[:16]}"


def positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"{field} must be a positive integer")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{field} must be a positive integer") from None
    if not math.isfinite(number) or number <= 0 or not number.is_integer():
        raise ValueError(f"{field} must be a positive integer")
    return int(number)


def optional_positive_int(value: Any, field: str) -> int | None:
    if value is None or value == "":
        return None
    return positive_int(value, field)


def bounded_positive_int(value: Any, default: int, hard_max: int, field: str) -> int:
    if value is None or value == "":
        return default
    number = positive_int(value, field)
    if number > hard_max:
        raise ValueError(f"{field} must be between 1 and {hard_max}")
    return number


def normalize_scan_limits(payload: dict[str, Any] | None) -> dict[str, Any]:
    payload = {} if payload is None else payload
    if not isinstance(payload, dict):
        raise ValueError("scan limits must be an object")
    mode_value = payload.get("crawl_mode")
    if mode_value is not None and not isinstance(mode_value, str):
        raise ValueError("crawl_mode must be full or sample")
    raw_mode = (mode_value or "").strip().lower()
    pages_value = payload.get("max_pages")
    has_explicit_pages = pages_value is not None and pages_value != ""
    if raw_mode and raw_mode not in {"full", "sample"}:
        raise ValueError("crawl_mode must be full or sample")
    if not raw_mode:
        raw_mode = "sample" if has_explicit_pages else "full"
    if raw_mode == "sample":
        max_pages = optional_positive_int(payload.get("max_pages"), "max_pages") or SAMPLE_DEFAULT_MAX_PAGES
        max_requests = bounded_positive_int(payload.get("max_requests"), SAMPLE_DEFAULT_MAX_REQUESTS, HARD_MAX_REQUESTS, "max_requests")
        max_seconds = bounded_positive_int(payload.get("max_seconds"), SAMPLE_DEFAULT_MAX_SECONDS, HARD_MAX_SECONDS, "max_seconds")
    else:
        max_pages = optional_positive_int(payload.get("max_pages"), "max_pages")
        max_requests = bounded_positive_int(payload.get("max_requests"), FULL_DEFAULT_MAX_REQUESTS, HARD_MAX_REQUESTS, "max_requests")
        max_seconds = bounded_positive_int(payload.get("max_seconds"), FULL_DEFAULT_MAX_SECONDS, HARD_MAX_SECONDS, "max_seconds")
    return {"crawl_mode": raw_mode, "max_pages": max_pages, "max_requests": max_requests, "max_seconds": max_seconds}


def normalize_crawl_url(value: str, keep_query: bool = False) -> str:
    raw = (value or "").strip()
    if not raw:
        raise ValueError("url is required")
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("only http and https URLs are supported")
    if parsed.username or parsed.password:
        raise ValueError("URLs with credentials are not supported")
    if not parsed.hostname:
        raise ValueError("URL host is required")
    host = parsed.hostname.rstrip(".").lower()
    if is_local_hostname(host):
        raise ValueError("local hostnames are not supported")
    try:
        ip = ipaddress.ip_address(host)
        if (
            not ip.is_global
            or ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError("private or reserved IP destinations are not supported")
    except ValueError as exc:
        if "destinations" in str(exc):
            raise
    netloc = host
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    path = parsed.path or "/"
    query = parsed.query if keep_query else ""
    return urllib.parse.urlunparse((parsed.scheme, netloc, path, "", query, ""))


def normalize_scan_url(value: str) -> str:
    return normalize_crawl_url(value, keep_query=False)


def is_local_hostname(host: str) -> bool:
    return (
        host in {"localhost", "localhost.localdomain"}
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
    )


def clamp_limit(value: Any, default: int, hard_max: int, minimum: int = 1) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(hard_max, number))


def same_site_hosts(host: str) -> set[str]:
    host = host.lower().rstrip(".")
    if host.startswith("www."):
        return {host, host[4:]}
    return {host, f"www.{host}"}


def allowed_ports_for_seed(parsed: urllib.parse.ParseResult) -> set[int]:
    default_port = 443 if parsed.scheme == "https" else 80
    seed_port = parsed.port or default_port
    return {seed_port, 80, 443}


def port_allowed(parsed: urllib.parse.ParseResult, allowed_ports: set[int]) -> bool:
    default_port = 443 if parsed.scheme == "https" else 80
    return (parsed.port or default_port) in allowed_ports


def url_key(url: str) -> str:
    try:
        normalized = normalize_crawl_url(url, keep_query=True)
    except ValueError:
        return ""
    parsed = urllib.parse.urlparse(normalized)
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, "", parsed.query, ""))


def short_words(value: str, limit: int = 35) -> str:
    words = re.findall(r"\S+", normalize_space(value))
    out = " ".join(words[:limit])
    if len(words) > limit:
        out += " ..."
    return out



CONTENT_SUPPRESSED_TAGS = {"script", "style", "nav", "footer", "aside", "noscript", "svg", "head", "template"}
CONTENT_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
CONTENT_BLOCK_TAGS = {"p", "li"}
CONTENT_HEADING_TAGS = {"h1", "h2", "h3", "h4"}
CONTENT_SCOPE_TAGS = {"main", "article"}


def hidden_attrs(attrs: dict[str, str]) -> bool:
    if "hidden" in attrs:
        return True
    if attrs.get("aria-hidden", "").lower() == "true":
        return True
    style = attrs.get("style", "").lower().replace(" ", "")
    return "display:none" in style or "visibility:hidden" in style


def same_url_host(left: str, right: str) -> bool:
    try:
        return (urllib.parse.urlparse(left).hostname or "").lower().removeprefix("www.") == (urllib.parse.urlparse(right).hostname or "").lower().removeprefix("www.")
    except Exception:
        return False


class ContentEvidenceParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.suppressed_depth = 0
        self.scope_depth = 0
        self.fallback_text: list[str] = []
        self.scoped_text: list[str] = []
        self.main_seen = False
        self.list_counts = {"document": 0, "main_or_article": 0}
        self.samples = {scope: {kind: [] for kind in ("paragraphs", "sections", "tables", "external_sources", "dates")} for scope in ("document", "main_or_article")}
        self.counts = {scope: {kind: 0 for kind in self.samples[scope]} for scope in self.samples}
        self.current_heading = ""
        self._block_tag = ""
        self._block_buffer: list[str] = []
        self._heading_tag = ""
        self._heading_buffer: list[str] = []
        self._link_href = ""
        self._link_buffer: list[str] = []
        self._time_active = False
        self._time_buffer: list[str] = []
        self._in_table = False
        self._table_scope = "document"
        self._table_headers: list[str] = []
        self._table_rows = 0
        self._row_has_cell = False
        self._cell_tag = ""
        self._cell_buffer: list[str] = []

    def record(self, kind: str, item: Any) -> None:
        limits = {"paragraphs": CONTENT_EVIDENCE_MAX_PARAGRAPHS, "sections": CONTENT_EVIDENCE_MAX_SECTIONS, "tables": CONTENT_EVIDENCE_MAX_TABLES, "external_sources": CONTENT_EVIDENCE_MAX_SOURCES, "dates": CONTENT_EVIDENCE_MAX_DATES}
        scopes = ["document"] + (["main_or_article"] if self.scope_depth else [])
        for scope in scopes:
            self.counts[scope][kind] += 1
            if len(self.samples[scope][kind]) < limits[kind]:
                self.samples[scope][kind].append(item)

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        attrs = {key.lower(): (value or "") for key, value in attrs_list}
        lower = tag.lower()
        if self.suppressed_depth:
            if lower not in CONTENT_VOID_TAGS:
                self.suppressed_depth += 1
            return
        if lower in CONTENT_SUPPRESSED_TAGS or hidden_attrs(attrs):
            if lower not in CONTENT_VOID_TAGS:
                self.suppressed_depth = 1
            return
        if lower in CONTENT_SCOPE_TAGS:
            if not self.scope_depth:
                self.current_heading = ""
            self.main_seen = True
            self.scope_depth += 1
        if lower == "li":
            self.list_counts["document"] += 1
            if self.scope_depth:
                self.list_counts["main_or_article"] += 1
        if lower in CONTENT_BLOCK_TAGS:
            self._block_tag = lower
            self._block_buffer = []
        elif lower in CONTENT_HEADING_TAGS:
            self._heading_tag = lower
            self._heading_buffer = []
        elif lower == "a" and attrs.get("href"):
            href = urllib.parse.urljoin(self.base_url, html.unescape(attrs["href"]).strip())
            parsed = urllib.parse.urlparse(href)
            if parsed.scheme in {"http", "https"} and parsed.hostname and not same_url_host(href, self.base_url):
                self._link_href = urllib.parse.urlunparse((parsed.scheme, parsed.netloc.lower(), parsed.path or "/", "", parsed.query, ""))
                self._link_buffer = []
        elif lower == "time":
            when = normalize_space(attrs.get("datetime", ""))
            if when:
                self.record("dates", when[:80])
            self._time_active = True
            self._time_buffer = []
        elif lower == "table":
            self._in_table = True
            self._table_scope = "main_or_article" if self.scope_depth else "document"
            self._table_headers = []
            self._table_rows = 0
        elif lower == "tr" and self._in_table:
            self._row_has_cell = False
        elif lower in {"th", "td"} and self._in_table:
            self._cell_tag = lower
            self._cell_buffer = []

    def handle_data(self, data: str) -> None:
        if self.suppressed_depth:
            return
        text = normalize_space(data)
        if not text:
            return
        self.fallback_text.append(text)
        if self.scope_depth:
            self.scoped_text.append(text)
        if self._block_tag:
            self._block_buffer.append(text)
        if self._heading_tag:
            self._heading_buffer.append(text)
        if self._link_href:
            self._link_buffer.append(text)
        if self._time_active:
            self._time_buffer.append(text)
        if self._cell_tag:
            self._cell_buffer.append(text)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        # HTMLParser emits an end event for self-closing <meta/> and <img/>.
        if lower in CONTENT_VOID_TAGS:
            return
        if self.suppressed_depth:
            self.suppressed_depth -= 1
            return
        if lower == self._block_tag:
            text = short_words(" ".join(self._block_buffer), 42)
            if text:
                self.record("paragraphs", {"section": self.current_heading, "excerpt": text, "scope": "main_or_article" if self.scope_depth else "document"})
            self._block_tag = ""
            self._block_buffer = []
        if lower == self._heading_tag:
            text = short_words(" ".join(self._heading_buffer), 18)
            if text:
                self.current_heading = text
                self.record("sections", {"heading": text, "scope": "main_or_article" if self.scope_depth else "document"})
            self._heading_tag = ""
            self._heading_buffer = []
        if lower == "a" and self._link_href:
            anchor = short_words(" ".join(self._link_buffer), 12)
            self.record("external_sources", {"url": self._link_href, "anchor": anchor, "near_text": self.current_heading, "scope": "main_or_article" if self.scope_depth else "document"})
            self._link_href = ""
            self._link_buffer = []
        if lower == "time" and self._time_active:
            when = short_words(" ".join(self._time_buffer), 10)
            if when:
                self.record("dates", when[:80])
            self._time_active = False
            self._time_buffer = []
        if lower == self._cell_tag:
            cell = short_words(" ".join(self._cell_buffer), 10)
            if cell:
                self._row_has_cell = True
                if self._cell_tag == "th" and len(self._table_headers) < 8:
                    self._table_headers.append(cell)
            self._cell_tag = ""
            self._cell_buffer = []
        if lower == "tr" and self._in_table and self._row_has_cell:
            self._table_rows += 1
            self._row_has_cell = False
        if lower == "table" and self._in_table:
            self.record("tables", {"headers": list(dict.fromkeys(self._table_headers))[:8], "row_count": self._table_rows, "scope": self._table_scope})
            self._in_table = False
            self._table_headers = []
            self._table_rows = 0
        if lower in CONTENT_SCOPE_TAGS and self.scope_depth:
            self.scope_depth -= 1

    def build(self, raw_truncated: bool) -> dict[str, Any]:
        scope = "main_or_article" if self.main_seen else "document"
        preferred = self.scoped_text if self.main_seen else self.fallback_text
        samples = self.samples[scope]
        counts = self.counts[scope]
        from recommendations import CRITERIA_WORDS
        words = re.findall(r"\b\w+\b", normalize_space(" ".join(preferred)))
        result = {
            "scope": scope,
            "coverage": "truncated" if raw_truncated else "full",
            "word_count": len(words),
            "list_item_count": self.list_counts[scope],
            "criteria_terms": sorted({word.lower() for word in words} & CRITERIA_WORDS),
            **samples,
        }
        for kind, singular in (("paragraphs", "paragraph"), ("sections", "section"), ("tables", "table"), ("external_sources", "external_source"), ("dates", "date")):
            result[singular + "_count"] = counts[kind]
            result[kind + "_truncated"] = counts[kind] > len(samples[kind])
        return result


def extract_content_evidence(raw_html: str, final_url: str, raw_truncated: bool = False) -> dict[str, Any]:
    parser = ContentEvidenceParser(final_url)
    parser.feed(raw_html[:MAX_HTML_CHARS])
    parser.close()
    return parser.build(raw_truncated)


class PageHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self.links: list[dict[str, str]] = []
        self.anchors: list[str] = []
        self.anchor_records: list[dict[str, str]] = []
        self.h1: list[str] = []
        self.h2: list[str] = []
        self.scripts: list[str] = []
        self.images: list[dict[str, Any]] = []
        self.heading_levels: list[int] = []
        self.has_js_container: bool = False
        self.has_bot_challenge: bool = False
        self._capture: str | None = None
        self._script_type = ""
        self._buffer: list[str] = []
        self._anchor_href = ""
        self._anchor_depth = 0
        self._anchor_buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key.lower(): (value or "") for key, value in attrs}
        lower = tag.lower()
        if self._anchor_href and lower not in CONTENT_VOID_TAGS:
            self._anchor_depth += 1
        if lower == "img":
            src = attr.get("src", "")
            alt_val = attr.get("alt")
            self.images.append({
                "src": src,
                "alt": alt_val or "",
                "has_alt": alt_val is not None,
            })
        elif lower in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            try:
                self.heading_levels.append(int(lower[1]))
            except ValueError:
                pass
            if lower in {"h1", "h2"}:
                self._capture = lower
                self._buffer = []
        elif lower in {"div", "main", "section"}:
            tag_id = (attr.get("id") or "").lower()
            if tag_id in {"root", "__next", "app", "main-app"}:
                self.has_js_container = True
            tag_class = (attr.get("class") or "").lower()
            if "cf-browser-verification" in tag_class or "cf-challenge" in tag_class:
                self.has_bot_challenge = True
        elif lower == "title":
            self._capture = "title"
            self._buffer = []
        elif lower == "script":
            self._script_type = attr.get("type", "").lower()
            if self._script_type == "application/ld+json":
                self._capture = "script"
                self._buffer = []
        elif lower == "meta":
            name = (attr.get("name") or attr.get("property") or "").lower()
            content = attr.get("content", "")
            if name and content:
                self.meta.setdefault(name, html.unescape(content).strip())
        elif lower == "link":
            self.links.append({"rel": attr.get("rel", ""), "href": attr.get("href", "")})
        elif lower == "a" and attr.get("href"):
            href = attr["href"]
            self.anchors.append(href)
            if not self._anchor_href:
                self._anchor_href = href
                self._anchor_depth = 1
                self._anchor_buffer = []

    def handle_data(self, data: str) -> None:
        if self._anchor_href:
            self._anchor_buffer.append(data)
        if self._capture:
            self._buffer.append(data)
        low = data.lower()
        if "cloudflare ray id" in low or "checking your browser" in low or "cf-browser-verification" in low:
            self.has_bot_challenge = True

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if self._anchor_href and lower not in CONTENT_VOID_TAGS:
            if lower == "a" and self._anchor_depth <= 1:
                self.anchor_records.append(
                    {
                        "href": self._anchor_href,
                        "anchor_text": short_words(" ".join(self._anchor_buffer), 12),
                    }
                )
                self._anchor_href = ""
                self._anchor_depth = 0
                self._anchor_buffer = []
            else:
                self._anchor_depth = max(1, self._anchor_depth - 1)
        if not self._capture:
            return
        if lower == self._capture or (lower == "script" and self._capture == "script"):
            text = normalize_space(" ".join(self._buffer))
            if self._capture == "title" and text:
                self.title_parts.append(text)
            elif self._capture == "h1" and text:
                self.h1.append(text[:220])
            elif self._capture == "h2" and text:
                self.h2.append(text[:220])
            elif self._capture == "script" and text:
                self.scripts.append(text)
            self._capture = None
            self._buffer = []
            self._script_type = ""


def parse_html(raw_html: str) -> PageHTMLParser:
    parser = PageHTMLParser()
    parser.feed(raw_html[:MAX_HTML_CHARS])
    parser.close()
    return parser


def tag_texts(raw_html: str, tag: str, limit: int = 12) -> list[str]:
    found = []
    for match in re.finditer(rf"(?is)<{tag}\b[^>]*>(.*?)</{tag}>", raw_html[:MAX_HTML_CHARS]):
        text = strip_html(match.group(1))
        if text:
            found.append(text[:220])
        if len(found) >= limit:
            break
    return found


def meta_content(raw_html: str, name: str) -> str:
    for match in re.finditer(r"(?is)<meta\b([^>]*)>", raw_html[:MAX_HTML_CHARS]):
        attrs = match.group(1)
        name_match = re.search(r"""(?is)\b(?:name|property)=["']([^"']+)["']""", attrs)
        if not name_match or name_match.group(1).lower() != name.lower():
            continue
        content_match = re.search(r"""(?is)\bcontent=["']([^"']*)["']""", attrs)
        if content_match:
            return html.unescape(content_match.group(1)).strip()
    return ""


def link_href(raw_html: str, rel_name: str) -> str:
    for match in re.finditer(r"(?is)<link\b([^>]*)>", raw_html[:MAX_HTML_CHARS]):
        attrs = match.group(1)
        rel_match = re.search(r"""(?is)\brel=["']([^"']+)["']""", attrs)
        if not rel_match or rel_name.lower() not in rel_match.group(1).lower().split():
            continue
        href_match = re.search(r"""(?is)\bhref=["']([^"']+)["']""", attrs)
        if href_match:
            return html.unescape(href_match.group(1)).strip()
    return ""


def title_from_html(raw_html: str) -> str:
    match = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw_html[:MAX_HTML_CHARS])
    return strip_html(match.group(1))[:220] if match else ""


def schema_types(raw_html: str) -> tuple[list[str], list[str]]:
    types: list[str] = []
    errors: list[str] = []
    for index, match in enumerate(
        re.finditer(
            r"""(?is)<script\b(?=[^>]*type=["']application/ld\+json["'])[^>]*>(.*?)</script>""",
            raw_html[:MAX_HTML_CHARS],
        )
    ):
        payload = html.unescape(match.group(1)).strip()
        if not payload:
            continue
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            errors.append(f"jsonld_{index}: {exc.msg}")
            continue
        collect_schema_types(data, types)
    return sorted(set(types))[:20], errors[:8]


def schema_types_from_scripts(scripts: list[str]) -> tuple[list[str], list[str]]:
    types: list[str] = []
    errors: list[str] = []
    for index, payload in enumerate(scripts[:20]):
        if not payload:
            continue
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            errors.append(f"jsonld_{index}: {exc.msg}")
            continue
        collect_schema_types(data, types)
    return sorted(set(types))[:20], errors[:8]


def has_jsonld_type(scripts: list[str], target_type: str) -> bool:
    """Return True when any parsed JSON-LD block contains target_type at any nested object."""
    def walk(value: Any, depth: int) -> bool:
        if depth > 12:
            return False
        if isinstance(value, dict):
            schema_type = value.get("@type")
            if isinstance(schema_type, str) and schema_type == target_type:
                return True
            if isinstance(schema_type, list) and target_type in schema_type:
                return True
            return any(walk(v, depth + 1) for v in value.values())
        if isinstance(value, list):
            return any(walk(item, depth + 1) for item in value[:40])
        return False

    for script in scripts:
        raw = script.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        if walk(data, 0):
            return True
    return False


def collect_schema_types(value: Any, out: list[str]) -> None:
    if isinstance(value, dict):
        schema_type = value.get("@type")
        if isinstance(schema_type, str):
            out.append(schema_type)
        elif isinstance(schema_type, list):
            out.extend(str(item) for item in schema_type[:4])
        graph = value.get("@graph")
        if isinstance(graph, list):
            for item in graph[:20]:
                collect_schema_types(item, out)
    elif isinstance(value, list):
        for item in value[:20]:
            collect_schema_types(item, out)


def extract_link_data(
    raw_html: str,
    base_url: str,
    allowed_hosts: set[str],
    allowed_ports: set[int],
    anchors: list[str] | None = None,
) -> tuple[list[str], list[str], bool]:
    links, excluded, truncated, _edges = extract_link_evidence(
        raw_html,
        base_url,
        allowed_hosts,
        allowed_ports,
        [{"href": href, "anchor_text": ""} for href in anchors] if anchors is not None else None,
    )
    return links, excluded, truncated


def extract_link_evidence(
    raw_html: str,
    base_url: str,
    allowed_hosts: set[str],
    allowed_ports: set[int],
    anchors: list[dict[str, str]] | None = None,
) -> tuple[list[str], list[str], bool, list[dict[str, str]]]:
    links: list[str] = []
    excluded: list[str] = []
    edges: list[dict[str, str]] = []
    seen: set[str] = set()
    seen_excluded: set[str] = set()
    truncated = False
    link_records = anchors if anchors is not None else [
        {"href": html.unescape(match.group(1)).strip(), "anchor_text": short_words(strip_html(match.group(2)), 12)}
        for match in re.finditer(r"""(?is)<a\b[^>]*\bhref=["']([^"']+)["'][^>]*>(.*?)</a>""", raw_html[:MAX_HTML_CHARS])
    ]
    for record in link_records:
        href = record.get("href", "")
        normalized = normalize_candidate_url(href, base_url, allowed_hosts, allowed_ports)
        if normalized:
            original_url = normalize_excluded_url(href, base_url, allowed_hosts, allowed_ports)
            if original_url and original_url != normalized and urllib.parse.urlparse(original_url).query:
                if original_url not in seen_excluded:
                    excluded.append(original_url)
                    seen_excluded.add(original_url)
            if normalized not in seen:
                if len(links) >= MAX_LINKS_PER_PAGE:
                    truncated = True
                    continue
                links.append(normalized)
                edges.append(
                    {
                        "source_url": base_url,
                        "destination_url": normalized,
                        "anchor_text": short_words(record.get("anchor_text", ""), 12),
                    }
                )
                seen.add(normalized)
            continue
        excluded_url = normalize_excluded_url(href, base_url, allowed_hosts, allowed_ports)
        if excluded_url and excluded_url not in seen_excluded:
            excluded.append(excluded_url)
            seen_excluded.add(excluded_url)
    return links, excluded, truncated, edges


def extract_links(
    raw_html: str,
    base_url: str,
    allowed_hosts: set[str],
    allowed_ports: set[int],
    anchors: list[str] | None = None,
) -> list[str]:
    return extract_link_data(raw_html, base_url, allowed_hosts, allowed_ports, anchors)[0]


def normalize_candidate_url(href: str, base_url: str, allowed_hosts: set[str], allowed_ports: set[int] | None = None) -> str:
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return ""
    absolute = urllib.parse.urljoin(base_url, href)
    query = urllib.parse.urlparse(absolute).query
    if query:
        tracking_keys = {"gclid", "dclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "_ga", "_gl"}
        parameters = urllib.parse.parse_qsl(query, keep_blank_values=True)
        if not parameters or any(not (key.lower().startswith("utm_") or key.lower() in tracking_keys) for key, _ in parameters):
            return ""
    try:
        normalized = normalize_scan_url(absolute)
    except ValueError:
        return ""
    parsed = urllib.parse.urlparse(normalized)
    if parsed.hostname not in allowed_hosts:
        return ""
    if allowed_ports is not None and not port_allowed(parsed, allowed_ports):
        return ""
    if SKIP_PATH_RE.search(parsed.path):
        return ""
    suffix = parsed.path.rsplit("/", 1)[-1].lower()
    if "." in suffix and f".{suffix.rsplit('.', 1)[-1]}" in ASSET_EXTENSIONS:
        return ""
    return normalized


def normalize_excluded_url(href: str, base_url: str, allowed_hosts: set[str], allowed_ports: set[int] | None = None) -> str:
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return ""
    absolute = urllib.parse.urljoin(base_url, href)
    try:
        normalized = normalize_crawl_url(absolute, keep_query=True)
    except ValueError:
        return ""
    parsed = urllib.parse.urlparse(normalized)
    if parsed.hostname not in allowed_hosts:
        return ""
    if allowed_ports is not None and not port_allowed(parsed, allowed_ports):
        return ""
    return normalized


def normalize_sitemap_candidate_url(href: str, base_url: str, allowed_hosts: set[str], allowed_ports: set[int] | None = None) -> str:
    if not href:
        return ""
    absolute = urllib.parse.urljoin(base_url, href)
    try:
        normalized = normalize_crawl_url(absolute, keep_query=True)
    except ValueError:
        return ""
    parsed = urllib.parse.urlparse(normalized)
    if parsed.hostname not in allowed_hosts:
        return ""
    if allowed_ports is not None and not port_allowed(parsed, allowed_ports):
        return ""
    if SKIP_PATH_RE.search(parsed.path):
        return ""
    suffix = parsed.path.rsplit("/", 1)[-1].lower()
    if "." in suffix and f".{suffix.rsplit('.', 1)[-1]}" in ASSET_EXTENSIONS:
        return ""
    return normalized


def canonical_observation(href: str, base_url: str) -> str:
    if not href:
        return ""
    absolute = urllib.parse.urljoin(base_url, html.unescape(href).strip())
    parsed = urllib.parse.urlparse(absolute)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return absolute.split("#", 1)[0]
    host = parsed.hostname.lower().rstrip(".")
    netloc = host
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urllib.parse.urlunparse((parsed.scheme.lower(), netloc, parsed.path or "/", parsed.params, parsed.query, ""))


def normalize_resource_url(href: str, base_url: str, allowed_hosts: set[str], allowed_ports: set[int] | None = None) -> str:
    if not href:
        return ""
    absolute = urllib.parse.urljoin(base_url, href)
    try:
        normalized = normalize_crawl_url(absolute, keep_query=True)
    except ValueError:
        return ""
    parsed = urllib.parse.urlparse(normalized)
    if parsed.hostname not in allowed_hosts:
        return ""
    if allowed_ports is not None and not port_allowed(parsed, allowed_ports):
        return ""
    return normalized


def parse_robots(text: str, robots_url: str) -> RobotsRules:
    groups: list[RobotsGroup] = []
    current_agents: list[str] = []
    current_rules: list[tuple[str, str]] = []
    sitemaps: list[str] = []
    saw_directive = False
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = [part.strip() for part in line.split(":", 1)]
        lower_key = key.lower()
        if lower_key == "sitemap" and value:
            sitemaps.append(urllib.parse.urljoin(robots_url, value))
            continue
        if lower_key == "user-agent":
            if saw_directive and (current_agents or current_rules):
                groups.append(RobotsGroup(current_agents, current_rules))
                current_agents = []
                current_rules = []
                saw_directive = False
            current_agents.append(value.lower())
            continue
        if lower_key in {"allow", "disallow"} and current_agents:
            saw_directive = True
            if value:
                current_rules.append((lower_key, value))
    if current_agents or current_rules:
        groups.append(RobotsGroup(current_agents, current_rules))

    selected = select_robots_rules(groups, USER_AGENT)
    return RobotsRules(True, selected, selected, sitemaps, "available")


def select_robots_rules(groups: list[RobotsGroup], user_agent: str) -> list[tuple[str, str]]:
    agent = user_agent.lower()
    best_specificity = -1
    selected: list[tuple[str, str]] = []
    for group in groups:
        specificity = -1
        for candidate in group.agents:
            token = candidate.strip().lower()
            if token == "*":
                specificity = max(specificity, 0)
            elif agent.startswith(token):
                specificity = max(specificity, len(token))
        if specificity > best_specificity:
            best_specificity = specificity
            selected = list(group.rules)
        elif specificity == best_specificity and specificity >= 0:
            selected.extend(group.rules)
    return selected if best_specificity >= 0 else []


def path_disallowed(path: str, rules: list[tuple[str, str]] | list[str]) -> bool:
    best_directive = ""
    best_length = -1
    for item in rules:
        if isinstance(item, tuple):
            directive, rule = item
        else:
            directive, rule = "disallow", item
        if not rule or not robots_rule_matches(path, rule):
            continue
        rule_length = len(rule.replace("*", "").rstrip("$"))
        if rule_length > best_length or (rule_length == best_length and directive == "allow"):
            best_directive = directive
            best_length = rule_length
    return best_directive == "disallow"


def robots_rule_matches(path: str, rule: str) -> bool:
    escaped = re.escape(rule).replace(r"\*", ".*")
    if escaped.endswith(r"\$"):
        pattern = "^" + escaped[:-2] + "$"
    else:
        pattern = "^" + escaped
    return bool(re.search(pattern, path))


class SiteScanner:
    def __init__(self, fetcher: Callable[..., dict[str, Any]] | None = None) -> None:
        self.default_fetcher = fetcher is None
        self.fetcher = fetcher or fetch_public_document

    def fetch_document(self, url: str, *, timeout_seconds: float, max_redirects: int, on_request: Callable[[str], Any], max_bytes: int | None = None) -> dict[str, Any]:
        if self.default_fetcher and max_bytes is not None:
            return self.fetcher(url, timeout_seconds=timeout_seconds, max_redirects=max_redirects, on_request=on_request, max_bytes=max_bytes)
        return self.fetcher(url, timeout_seconds=timeout_seconds, max_redirects=max_redirects, on_request=on_request)

    def scan(
        self,
        url: str,
        limits: dict[str, Any] | None,
        update: Callable[[dict[str, Any]], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        normalized_limits = normalize_scan_limits(limits)
        crawl_mode = normalized_limits["crawl_mode"]
        max_pages = normalized_limits["max_pages"]
        max_requests = normalized_limits["max_requests"]
        max_seconds = normalized_limits["max_seconds"]
        start_url = normalize_scan_url(url)
        parsed_start = urllib.parse.urlparse(start_url)
        allowed_hosts = same_site_hosts(parsed_start.hostname or "")
        allowed_ports = allowed_ports_for_seed(parsed_start)
        started = time.monotonic()
        requests = 0
        warnings: list[str] = [RAW_HTML_SCOPE_WARNING]
        resources: list[dict[str, Any]] = []
        pages: list[dict[str, Any]] = []
        discovered_keys: set[str] = set()
        seen_pages: set[str] = set()
        frontier: deque[str] = deque()
        failed_urls: list[str] = []
        blocked_urls: list[str] = []
        skipped_urls: list[str] = []
        sitemap_seen: set[str] = set()
        sitemap_discovered_keys: set[str] = set()
        discovery_limited = False
        sitemap_parse_failed = False
        stopping_reason: str | None = None
        status = "running"
        last_publish_pages = 0
        last_publish_elapsed = 0.0

        result = self.empty_result(start_url, crawl_mode, max_pages, max_requests, max_seconds)

        def elapsed() -> float:
            return max(0.0, time.monotonic() - started)

        def unique_append(items: list[str], value: str) -> None:
            if value and value not in items:
                items.append(value)

        def add_frontier(candidate: str, source: str = "link") -> bool:
            nonlocal discovery_limited
            key = url_key(candidate)
            if key and source == "sitemap":
                sitemap_discovered_keys.add(key)
            if not key or key in discovered_keys:
                return False
            if len(discovered_keys) >= MAX_FRONTIER_URLS:
                discovery_limited = True
                if "URL discovery limit reached before the crawlable frontier was exhausted." not in warnings:
                    warnings.append("URL discovery limit reached before the crawlable frontier was exhausted.")
                unique_append(skipped_urls, candidate)
                return False
            discovered_keys.add(key)
            frontier.append(candidate)
            return True

        add_frontier(start_url)

        def pending_urls() -> list[str]:
            return [item for item in frontier if url_key(item) not in seen_pages]

        def coverage() -> dict[str, Any]:
            pending = pending_urls()
            complete = (
                status == "completed"
                and not pending
                and not failed_urls
                and not discovery_limited
                and not sitemap_parse_failed
            )
            return {
                "complete": complete,
                "discovered": len(discovered_keys),
                "checked": sum(1 for page in pages if 200 <= int(page.get("status_code") or 0) < 400),
                "remaining": len(pending),
                "failed": len(failed_urls),
                "blocked": len(blocked_urls),
                "skipped": len(skipped_urls),
                "sitemaps_checked": len([item for item in resources if item.get("type") == "sitemap"]),
                "pending_urls": pending,
                "failed_urls": list(failed_urls),
                "blocked_urls": list(blocked_urls),
                "skipped_urls": list(skipped_urls),
                "discovery_limited": discovery_limited,
            }

        def progress() -> dict[str, Any]:
            return {
                "pages_scanned": len(pages),
                "requests": requests,
                "elapsed_seconds": round(elapsed(), 3),
                "remaining_urls": coverage()["remaining"],
            }

        def publish(force: bool = False) -> None:
            nonlocal result, last_publish_pages, last_publish_elapsed
            current_elapsed = elapsed()
            if not force and update is not None:
                if len(pages) == 0:
                    return
                if len(pages) != 1 and len(pages) - last_publish_pages < 25 and current_elapsed - last_publish_elapsed < 2.0:
                    return
            public_pages = public_page_records(pages)
            current_coverage = coverage()
            result.update(
                {
                    "status": status,
                    "updated_at": utc_now(),
                    "progress": progress(),
                    "pages": public_pages,
                    "resources": list(resources),
                    "warnings": list(warnings),
                    "coverage": current_coverage,
                    "link_graph": unknown_link_graph("scan_in_progress"),
                    "project_hint": infer_project_hint(start_url, pages),
                    "roles": roles_for_scan(status, pages),
                }
            )
            last_publish_pages = len(pages)
            last_publish_elapsed = current_elapsed
            if update is not None:
                update(dict(result))

        def remaining_timeout(ceiling: float = 6.0) -> float:
            remaining = max_seconds - elapsed()
            if remaining <= 0:
                raise ScanStopped("time_limit")
            return max(0.1, min(ceiling, remaining))

        def admit_request(request_url: str, robots_rules: RobotsRules | None = None) -> float:
            nonlocal requests
            if cancelled and cancelled():
                raise ScanStopped("cancelled", "cancelled")
            normalized = normalize_crawl_url(request_url, keep_query=True)
            parsed = urllib.parse.urlparse(normalized)
            if parsed.hostname not in allowed_hosts or not port_allowed(parsed, allowed_ports):
                raise ScanStopped("redirect_out_of_scope")
            request_path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
            if robots_rules is not None and path_disallowed(request_path, robots_rules.rules):
                raise ScanStopped("robots_disallow")
            if requests >= max_requests:
                raise ScanStopped("request_limit")
            requests += 1
            return remaining_timeout()

        try:
            robots = self.fetch_robots(start_url, admit_request, remaining_timeout())
            resources.append({"type": "robots", "url": robots_url_for(start_url), "status": robots.status})
            if robots.error_code:
                resources[-1]["error_code"] = robots.error_code
            if robots.warning:
                warnings.append(robots.warning)
            publish(force=True)
            if not robots.allowed:
                raise ScanStopped("robots_unavailable")
            if path_disallowed(parsed_start.path or "/", robots.rules):
                warnings.append("Robots rules disallow the submitted path.")
                unique_append(blocked_urls, start_url)
                raise ScanStopped("robots_disallow")
            initial_sitemaps = robots.sitemaps or [urllib.parse.urljoin(start_url, "/sitemap.xml")]
            for sitemap_url in initial_sitemaps:
                sitemap_parse_failed = self.collect_sitemap_urls(
                    sitemap_url,
                    lambda request_url: admit_request(request_url, robots),
                    allowed_hosts,
                    allowed_ports,
                    lambda candidate: add_frontier(candidate, "sitemap"),
                    resources,
                    warnings,
                    sitemap_seen,
                    optional=not bool(robots.sitemaps),
                    timeout_seconds=remaining_timeout(),
                ) or sitemap_parse_failed
                publish(force=True)
            discovery_limited = discovery_limited or any("discovery" in warning.lower() or "truncated" in warning.lower() for warning in warnings)

            while frontier:
                if cancelled and cancelled():
                    raise ScanStopped("cancelled", "cancelled")
                if elapsed() > max_seconds:
                    raise ScanStopped("time_limit")
                if max_pages is not None and len(pages) >= max_pages:
                    stopping_reason = "page_limit"
                    warnings.append("Page limit reached before the crawlable frontier was exhausted.")
                    status = "partial"
                    break
                current = frontier.popleft()
                key = url_key(current)
                if not key or key in seen_pages:
                    continue
                seen_pages.add(key)
                parsed = urllib.parse.urlparse(current)
                if parsed.hostname not in allowed_hosts or not port_allowed(parsed, allowed_ports):
                    unique_append(skipped_urls, current)
                    continue
                if SKIP_PATH_RE.search(parsed.path):
                    unique_append(skipped_urls, current)
                    continue
                request_path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
                if path_disallowed(request_path, robots.rules):
                    unique_append(blocked_urls, current)
                    warnings.append(f"Robots disallowed {parsed.path or '/'}.")
                    continue
                try:
                    document = self.fetch_document(
                        current,
                        timeout_seconds=remaining_timeout(),
                        max_redirects=3,
                        on_request=lambda request_url: admit_request(request_url, robots),
                        max_bytes=HTML_FETCH_MAX_BYTES,
                    )
                except ScanStopped as exc:
                    if exc.reason in {"robots_disallow"}:
                        unique_append(blocked_urls, current)
                        continue
                    if exc.reason in {"redirect_out_of_scope"}:
                        unique_append(skipped_urls, current)
                        warnings.append(f"Redirect left allowed host scope: {current}")
                        continue
                    seen_pages.discard(key)
                    frontier.appendleft(current)
                    raise
                except Exception:
                    unique_append(failed_urls, current)
                    warnings.append(f"Fetch failed for {current}; continuing with remaining URLs.")
                    publish()
                    continue
                try:
                    final_url = normalize_crawl_url(document.get("url", current), keep_query=True)
                except ValueError:
                    unique_append(skipped_urls, current)
                    warnings.append(f"Document URL could not be normalized after fetch: {current}")
                    continue
                final_parsed = urllib.parse.urlparse(final_url)
                if final_parsed.hostname not in allowed_hosts or not port_allowed(final_parsed, allowed_ports):
                    unique_append(skipped_urls, current)
                    warnings.append(f"Redirect left allowed host scope: {current}")
                    continue
                final_path = (final_parsed.path or "/") + ("?" + final_parsed.query if final_parsed.query else "")
                if path_disallowed(final_path, robots.rules):
                    unique_append(blocked_urls, final_url)
                    continue
                content_type = str(document.get("content_type") or "")
                if "html" not in content_type.lower() and content_type:
                    resources.append({"type": "document", "url": final_url, "status": "non_html", "content_type": content_type})
                    unique_append(skipped_urls, final_url)
                    continue
                page = page_from_document(document, final_url, len(pages) + 1, allowed_hosts, allowed_ports)
                pages.append(page)
                if int(document.get("status_code") or 0) >= 400:
                    unique_append(failed_urls, current)
                    warnings.append(f"HTTP {document['status_code']} for {current}; response saved and crawl continuing.")
                    publish()
                    continue
                for excluded in page.get("_excluded_links", []):
                    unique_append(skipped_urls, excluded)
                if page.get("internal_links_truncated"):
                    discovery_limited = True
                    if "Per-page link discovery limit reached; remaining links were excluded from discovery." not in warnings:
                        warnings.append("Per-page link discovery limit reached; remaining links were excluded from discovery.")
                for link in page["internal_links"]:
                    add_frontier(link)
                publish()
            if status == "running":
                if failed_urls:
                    stopping_reason = "failed_pages"
                    status = "partial"
                elif discovery_limited or sitemap_parse_failed:
                    stopping_reason = "discovery_limited"
                    status = "partial"
                elif frontier:
                    stopping_reason = "frontier_remaining"
                    status = "partial"
                else:
                    status = "completed"
                    stopping_reason = "completed"
        except ScanStopped as exc:
            status = exc.status
            stopping_reason = exc.reason
            if exc.reason not in {"cancelled", "completed"}:
                warnings.append(f"Scan incomplete: {exc.reason}.")
        except Exception as exc:
            status = "failed" if not pages else "partial"
            stopping_reason = "error"
            result["error"] = f"scan_failed: {exc.__class__.__name__}"
            warnings.append("Scan stopped after a fetch or parse error.")

        findings = build_findings(pages, warnings, sitemap_discovered_keys)
        buyer_questions = build_buyer_questions(pages, result["url"])
        public_pages = public_page_records(pages)
        final_coverage = coverage()
        result.update(
            {
                "status": status,
                "updated_at": utc_now(),
                "completed_at": utc_now(),
                "progress": progress(),
                "pages": public_pages,
                "findings": findings,
                "buyer_questions": buyer_questions,
                "resources": resources,
                "roles": roles_for_scan(status, pages),
                "warnings": warnings,
                "coverage": final_coverage,
                "link_graph": build_link_graph(pages, start_url, final_coverage, sitemap_discovered_keys),
                "stopping_reason": stopping_reason,
                "project_hint": infer_project_hint(start_url, pages),
            }
        )
        if update is not None:
            update(dict(result))
        return result

    def empty_result(self, url: str, crawl_mode: str, max_pages: int | None, max_requests: int, max_seconds: int) -> dict[str, Any]:
        now = utc_now()
        return {
            "id": new_id("scan"),
            "url": url,
            "status": "queued",
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
            "collection_mode": "public-html",
            "crawl_mode": crawl_mode,
            "project_hint": infer_project_hint(url, []),
            "limits": {"max_pages": max_pages, "max_requests": max_requests, "max_seconds": max_seconds},
            "progress": {"pages_scanned": 0, "requests": 0, "elapsed_seconds": 0.0, "remaining_urls": 0},
            "coverage": {
                "complete": False,
                "discovered": 0,
                "checked": 0,
                "remaining": 0,
                "failed": 0,
                "blocked": 0,
                "skipped": 0,
                "sitemaps_checked": 0,
                "pending_urls": [],
                "failed_urls": [],
                "blocked_urls": [],
                "skipped_urls": [],
                "discovery_limited": False,
            },
            "pages": [],
            "findings": [],
            "buyer_questions": [],
            "resources": [],
            "roles": roles_for_scan("queued"),
            "warnings": [],
            "link_graph": unknown_link_graph(),
            "stopping_reason": None,
            "error": None,
            "changes": None,
        }

    def fetch_robots(self, start_url: str, on_request: Callable[[str], Any], timeout_seconds: float = 6.0) -> RobotsRules:
        robots_url = robots_url_for(start_url)
        try:
            document = self.fetch_document(robots_url, timeout_seconds=timeout_seconds, max_redirects=2, on_request=on_request, max_bytes=ROBOTS_FETCH_MAX_BYTES)
        except ScanStopped:
            raise
        except Exception as exc:
            code = public_fetch_error_code(exc)
            return RobotsRules(False, [], [], [], "unavailable", f"Robots fetch failed ({code}); scan stopped incomplete.", code)
        status_code = int(document.get("status_code") or 0)
        if status_code == 404:
            return RobotsRules(True, [], [], [], "missing")
        if status_code in {429} or status_code >= 500:
            return RobotsRules(False, [], [], [], f"http_{status_code}", f"Robots returned HTTP {status_code}; scan stopped incomplete.")
        if status_code >= 400:
            return RobotsRules(True, [], [], [], f"http_{status_code}", f"Robots returned HTTP {status_code}; treating as no crawl rules.")
        return parse_robots(str(document.get("html") or document.get("text") or ""), robots_url)

    def collect_sitemap_urls(
        self,
        sitemap_url: str,
        on_request: Callable[[str], Any],
        allowed_hosts: set[str],
        allowed_ports: set[int],
        add_url: Callable[[str], bool],
        resources: list[dict[str, Any]],
        warnings: list[str],
        sitemap_seen: set[str],
        optional: bool = False,
        timeout_seconds: float = 6.0,
    ) -> bool:
        parse_failed = False
        sitemap_queue: deque[str] = deque()
        first = normalize_resource_url(sitemap_url, sitemap_url, allowed_hosts, allowed_ports)
        if first:
            sitemap_queue.append(first)
        elif not optional:
            warnings.append(f"Sitemap URL outside crawl scope: {sitemap_url}")
            return True
        while sitemap_queue:
            current = sitemap_queue.popleft()
            key = url_key(current)
            if not key or key in sitemap_seen:
                continue
            sitemap_seen.add(key)
            try:
                document = self.fetch_document(current, timeout_seconds=timeout_seconds, max_redirects=2, on_request=on_request, max_bytes=SITEMAP_FETCH_MAX_BYTES)
            except ScanStopped:
                raise
            except Exception as exc:
                if not optional:
                    warnings.append(f"Sitemap fetch failed: {exc.__class__.__name__}.")
                    parse_failed = True
                continue
            status_code = int(document.get("status_code") or 0)
            final_url = str(document.get("url") or current)
            resources.append({"type": "sitemap", "url": final_url, "status": f"http_{status_code}"})
            if status_code >= 400:
                if not optional:
                    warnings.append(f"Sitemap returned HTTP {status_code}: {current}")
                    parse_failed = True
                continue
            xml = str(document.get("html") or document.get("text") or "")
            if document.get("truncated") or len(xml) > MAX_XML_CHARS:
                warnings.append(f"Sitemap was truncated before complete parsing: {current}")
                xml = xml[:MAX_XML_CHARS]
                parse_failed = True
            lower_xml = xml.lower()
            locs = re.findall(r"(?is)<loc[^>]*>(.*?)</loc>", xml)
            if "<sitemapindex" in lower_xml:
                for loc in locs:
                    child = normalize_resource_url(strip_html(loc), current, allowed_hosts, allowed_ports)
                    if child and url_key(child) not in sitemap_seen:
                        sitemap_queue.append(child)
                continue
            if "<urlset" not in lower_xml and locs:
                warnings.append(f"Sitemap XML shape was unclear; treating loc entries as URLs: {current}")
                parse_failed = True
            elif "<urlset" not in lower_xml and not locs:
                if xml.strip() and not optional:
                    warnings.append(f"Sitemap XML could not be parsed: {current}")
                    parse_failed = True
                continue
            for loc in locs:
                raw_loc = strip_html(loc)
                normalized = normalize_sitemap_candidate_url(raw_loc, current, allowed_hosts, allowed_ports)
                if normalized:
                    add_url(normalized)
        return parse_failed


def robots_url_for(start_url: str) -> str:
    parsed = urllib.parse.urlparse(start_url)
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, "/robots.txt", "", "", ""))


def page_from_document(
    document: dict[str, Any],
    final_url: str,
    index: int,
    allowed_hosts: set[str],
    allowed_ports: set[int] | None = None,
) -> dict[str, Any]:
    raw_source = str(document.get("html") or "")
    raw_truncated = len(raw_source) > MAX_HTML_CHARS
    raw_html = raw_source[:MAX_HTML_CHARS]
    text = strip_html(raw_html)
    parsed = parse_html(raw_html)
    content_evidence = extract_content_evidence(raw_html, final_url, raw_truncated)
    title = parsed.title_parts[0] if parsed.title_parts else ""
    canonical_raw = ""
    for link in parsed.links:
        rel_tokens = link.get("rel", "").lower().split()
        if "canonical" in rel_tokens:
            canonical_raw = link.get("href", "")
            break
    canonical = canonical_observation(canonical_raw, final_url) if canonical_raw else ""
    types, jsonld_errors = schema_types_from_scripts(parsed.scripts)
    has_search_action = "SearchAction" in types or has_jsonld_type(parsed.scripts, "SearchAction")
    og_image_raw = parsed.meta.get("og:image", "").strip()
    og_image = urllib.parse.urljoin(final_url, og_image_raw)[:400] if og_image_raw else ""
    anchor_records = list(parsed.anchor_records)
    recorded_hrefs = {record.get("href", "") for record in anchor_records}
    anchor_records.extend({"href": href, "anchor_text": ""} for href in parsed.anchors if href not in recorded_hrefs)
    links, excluded_links, links_truncated, link_edges = extract_link_evidence(raw_html, final_url, allowed_hosts, allowed_ports or {80, 443}, anchor_records)
    images_count = len(parsed.images)
    images_missing_alt = sum(1 for img in parsed.images if not img.get("has_alt") or not img.get("alt", "").strip())
    first_image_missing_alt = bool(parsed.images and not parsed.images[0].get("has_alt"))
    placeholder_matches = sorted({
        match.group(0).lower()
        for match in re.finditer(r"\b(?:lorem ipsum|dolor sit amet|consectetur adipiscing)\b", text, re.I)
    })[:5]
    heading_skips: list[tuple[int, int]] = []
    for prev, curr in zip(parsed.heading_levels, parsed.heading_levels[1:]):
        if curr > prev + 1:
            heading_skips.append((prev, curr))
    # Semantic SEO IR-zone & microsemantics signals (Koray L07/L10, L49/L70, L73)
    path_segments = [seg for seg in urllib.parse.urlparse(final_url).path.lower().split("/") if seg]
    redundant_url_segments: list[str] = []
    for prev_seg, curr_seg in zip(path_segments, path_segments[1:]):
        prev_tokens = {t for t in re.split(r"[^a-z0-9]+", prev_seg) if len(t) >= 4 and not t.isdigit()}
        curr_tokens = {t for t in re.split(r"[^a-z0-9]+", curr_seg) if len(t) >= 4 and not t.isdigit()}
        overlap = sorted(prev_tokens & curr_tokens)
        if overlap:
            redundant_url_segments.append(f"/{prev_seg}/{curr_seg} ({', '.join(overlap[:2])})")
    numbered_citation_links = sum(
        1
        for rec in anchor_records
        if str(rec.get("href") or "").startswith("#")
        and re.fullmatch(r"\[\d+\]", str(rec.get("anchor_text") or "").strip())
    )
    first_word_heading_link_count = len(
        re.findall(r"</h[12]>\s*<p(?:\s[^>]*)?>\s*<a\b", raw_html, re.I)
    )
    word_count = len(re.findall(r"\b\w+\b", text))
    status_code = int(document.get("status_code") or 0)
    is_js_rendering_suspected = bool(parsed.has_js_container and word_count < 30 and len(links) == 0)
    is_bot_blocked = bool(parsed.has_bot_challenge or status_code in {403, 429})
    return {
        "id": f"page_{index:03d}",
        "url": final_url,
        "status_code": int(document.get("status_code") or 0),
        "collected_at": utc_now(),
        "title": title[:220],
        "meta_description": parsed.meta.get("description", "")[:360],
        "canonical": canonical,
        "og_image": og_image,
        "meta_robots": parsed.meta.get("robots", "")[:180],
        "h1": parsed.h1[:8],
        "h2": parsed.h2[:12],
        "schema_types": types,
        "has_search_action": has_search_action,
        "jsonld_errors": jsonld_errors,
        "word_count": word_count,
        "images_count": images_count,
        "images_missing_alt_count": images_missing_alt,
        "first_image_missing_alt": first_image_missing_alt,
        "placeholder_text_matches": placeholder_matches,
        "heading_skips": [f"H{prev}->H{curr}" for prev, curr in heading_skips],
        "redundant_url_segments": redundant_url_segments[:5],
        "numbered_citation_links": numbered_citation_links,
        "first_word_heading_link_count": first_word_heading_link_count,
        "is_js_rendering_suspected": is_js_rendering_suspected,
        "is_bot_blocked": is_bot_blocked,
        "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        "text_excerpt": short_words(text, 45),
        "content_evidence": content_evidence,
        "internal_links": links,
        "internal_link_count": len(links),
        "internal_links_truncated": links_truncated,
        "_internal_link_edges": link_edges,
        "_excluded_links": excluded_links,
        "content_type": str(document.get("content_type") or ""),
        "raw_html_only": True,
        "_raw_html": raw_html,
    }


def public_page_records(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    public_pages: list[dict[str, Any]] = []
    for page in pages:
        record = {key: value for key, value in page.items() if key not in {"_raw_html", "_excluded_links", "_internal_link_edges"}}
        links = list(record.get("internal_links") or [])
        record["internal_link_count"] = int(record.get("internal_link_count") or len(links))
        record["internal_links_truncated"] = bool(record.get("internal_links_truncated") or len(links) > 100)
        record["internal_links"] = links[:100]
        public_pages.append(record)
    return public_pages


def unknown_link_graph(reason: str = "legacy_or_not_built") -> dict[str, Any]:
    return {
        "status": "unknown",
        "complete": False,
        "truncated": False,
        "reason": reason,
        "edge_limit": MAX_LINK_GRAPH_EDGES,
        "edge_count": 0,
        "edge_total_count": 0,
        "edges": [],
        "pages": [],
        "orphan_candidates": {"status": "unknown", "urls": []},
        "stats": {
            "page_count": 0,
            "crawled_page_count": 0,
            "edge_count": 0,
            "edge_total_count": 0,
            "sitemap_discovered_count": 0,
            "orphan_candidate_count": 0,
            "unreachable_count": 0,
            "deep_pages_gt3": None,
            "max_click_depth": None,
        },
    }


def build_link_graph(
    pages: list[dict[str, Any]],
    start_url: str,
    coverage: dict[str, Any],
    sitemap_discovered_keys: set[str],
) -> dict[str, Any]:
    if not pages:
        return unknown_link_graph("no_crawled_pages")
    if not all("_internal_link_edges" in page for page in pages):
        return unknown_link_graph("link_edges_unavailable")

    page_keys = {url_key(str(page.get("url") or "")): str(page.get("url") or "") for page in pages}
    page_keys = {key: value for key, value in page_keys.items() if key and value}
    inlinks: dict[str, set[str]] = {key: set() for key in page_keys}
    adjacency: dict[str, set[str]] = {key: set() for key in page_keys}
    retained_edges: list[dict[str, str]] = []
    total_edges = 0
    edges_truncated = False
    link_discovery_truncated = any(bool(page.get("internal_links_truncated")) for page in pages)

    for page in pages:
        source_url = str(page.get("url") or "")
        source_key = url_key(source_url)
        if not source_key:
            continue
        for edge in page.get("_internal_link_edges") or []:
            destination_url = str(edge.get("destination_url") or "")
            destination_key = url_key(destination_url)
            if not destination_key:
                continue
            total_edges += 1
            if len(retained_edges) < MAX_LINK_GRAPH_EDGES:
                retained_edges.append(
                    {
                        "source_url": source_url,
                        "destination_url": destination_url,
                        "anchor_text": short_words(str(edge.get("anchor_text") or ""), 12),
                    }
                )
            else:
                edges_truncated = True
            if destination_key in page_keys:
                inlinks[destination_key].add(source_key)
                adjacency.setdefault(source_key, set()).add(destination_key)

    depths: dict[str, int] = {}
    start_key = url_key(start_url)
    if start_key in page_keys:
        queue: deque[str] = deque([start_key])
        depths[start_key] = 0
        while queue:
            current = queue.popleft()
            for destination in sorted(adjacency.get(current, set()), key=lambda key: page_keys.get(key, key)):
                if destination not in depths:
                    depths[destination] = depths[current] + 1
                    queue.append(destination)

    graph_complete = bool(coverage.get("complete")) and not link_discovery_truncated and not edges_truncated
    graph_status = "complete" if graph_complete else "incomplete"
    inlinks_truncated = link_discovery_truncated
    graph_pages: list[dict[str, Any]] = []
    orphan_urls: list[str] = []

    for page in pages:
        page_url = str(page.get("url") or "")
        key = url_key(page_url)
        sitemap_discovered = key in sitemap_discovered_keys
        inlink_count = len(inlinks.get(key, set()))
        click_depth = depths.get(key)
        page_summary = {
            "url": page_url,
            "crawled": True,
            "sitemap_discovered": sitemap_discovered,
            "inlink_count": inlink_count,
            "outlink_count": int(page.get("internal_link_count") or 0),
            "click_depth": click_depth,
            "inlinks_truncated": inlinks_truncated,
            "outlinks_truncated": bool(page.get("internal_links_truncated")),
        }
        graph_pages.append(page_summary)
        if graph_complete and sitemap_discovered and page_url != start_url and inlink_count == 0:
            orphan_urls.append(page_url)

    reachable_depths = [page["click_depth"] for page in graph_pages if page["click_depth"] is not None]
    orphan_status = "known_within_complete_graph" if graph_complete else "unknown_due_to_incomplete_graph"
    return {
        "status": graph_status,
        "complete": graph_complete,
        "truncated": link_discovery_truncated or edges_truncated,
        "reason": None if graph_complete else "coverage_or_link_discovery_incomplete",
        "edge_limit": MAX_LINK_GRAPH_EDGES,
        "edge_count": len(retained_edges),
        "edge_total_count": total_edges,
        "edges": retained_edges,
        "pages": graph_pages,
        "orphan_candidates": {
            "status": orphan_status,
            "urls": orphan_urls if graph_complete else [],
        },
        "stats": {
            "page_count": len(graph_pages),
            "crawled_page_count": len(graph_pages),
            "edge_count": len(retained_edges),
            "edge_total_count": total_edges,
            "sitemap_discovered_count": sum(1 for page in graph_pages if page["sitemap_discovered"]),
            "orphan_candidate_count": len(orphan_urls) if graph_complete else 0,
            "unreachable_count": sum(1 for page in graph_pages if page["click_depth"] is None),
            "deep_pages_gt3": sum(1 for page in graph_pages if isinstance(page["click_depth"], int) and page["click_depth"] > 3) if graph_complete else None,
            "max_click_depth": max(reachable_depths) if reachable_depths else None,
        },
    }


def clean_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def domain_stem(domain: str) -> str:
    host = (domain or "").lower().removeprefix("www.")
    first = host.split(".")[0]
    return clean_token(first)


def title_segments(title: str) -> list[str]:
    return [segment.strip() for segment in re.split(r"\s*(?:\||—|–|-)\s*", title or "") if segment.strip()]


def schema_names_from_page(page: dict[str, Any]) -> list[str]:
    raw_html = str(page.get("_raw_html") or "")
    if not raw_html:
        return []
    parsed = parse_html(raw_html)
    names: list[str] = []
    for payload in parsed.scripts[:20]:
        try:
            collect_schema_names(json.loads(payload), names)
        except json.JSONDecodeError:
            continue
    return [name for name in names if name][:5]


def collect_schema_names(value: Any, out: list[str]) -> None:
    if isinstance(value, dict):
        schema_type = value.get("@type")
        name = value.get("name")
        if isinstance(name, str) and schema_type in {"Organization", "WebSite", "LocalBusiness"}:
            out.append(name.strip())
        graph = value.get("@graph")
        if isinstance(graph, list):
            for item in graph[:20]:
                collect_schema_names(item, out)
    elif isinstance(value, list):
        for item in value[:20]:
            collect_schema_names(item, out)


def infer_brand(domain: str, home: dict[str, Any]) -> tuple[str, str]:
    stem = domain_stem(domain)
    title = str(home.get("title") or "").strip()
    for name in schema_names_from_page(home):
        if stem and stem in clean_token(name):
            return name[:100], "WebSite/Organization schema name matching domain stem"
    segments = title_segments(title)
    for segment in segments:
        if stem and stem in clean_token(segment):
            return segment[:100], "title segment matching domain stem"
    if segments:
        return segments[-1][:100], "last title segment fallback"
    return domain.split(".")[0].replace("-", " ").title()[:100], "submitted URL domain"


def page_purpose(home: dict[str, Any], brand: str) -> str:
    description = normalize_space(str(home.get("meta_description") or ""))
    headings = [normalize_space(value) for value in home.get("h1", []) if normalize_space(value)]
    title = normalize_space(str(home.get("title") or ""))
    source = description or (headings[0] if headings else title)
    for segment in title_segments(source):
        if clean_token(segment) == clean_token(brand):
            source = source.replace(segment, " ")
    source = normalize_space(re.sub(re.escape(brand), " ", source, flags=re.I)) if brand else source
    combined = " ".join([description, title, " ".join(headings)]).lower()
    if "quote" in combined:
        if re.search(r"\b(local|zip|nearby|service area)\b", combined):
            return "local service quotes"
        return "service quotes"
    source = re.sub(r"^(compare|find|enter|request|get|learn about)\s+", "", source, flags=re.I).strip()
    return short_words(source or "this website", 12)


def infer_project_hint(start_url: str, pages: list[dict[str, Any]]) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(start_url)
    domain = parsed.hostname or ""
    home = pages[0] if pages else {}
    brand, basis = infer_brand(domain, home) if pages else (
        domain.split(".")[0].replace("-", " ").title()[:100],
        "submitted URL domain",
    )
    combined = " ".join(
        [
            str(home.get("title") or ""),
            str(home.get("meta_description") or ""),
            " ".join(home.get("h1") or []),
            " ".join(home.get("h2") or []),
        ]
    ).lower()
    scenario = None
    if re.search(r"\b(software|platform|dashboard|workflow|api|saas|app)\b", combined):
        scenario = "software"
    elif re.search(r"\b(shop|store|jacket|product|gear|materials|shipping)\b", combined):
        scenario = "product"
    elif re.search(r"\b(near|local|hours|appointment|clinic|studio|service area)\b", combined):
        scenario = "local"
    return {"brand": brand[:100], "domain": domain, "scenario": scenario, "basis": basis, "inferred": True}


def build_findings(
    pages: list[dict[str, Any]],
    warnings: list[str],
    sitemap_discovered_keys: set[str] | None = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    incomplete_warnings = [warning for warning in warnings if warning != RAW_HTML_SCOPE_WARNING]
    if incomplete_warnings:
        findings.append(
            finding(
                "technical",
                "Scan coverage was incomplete",
                "info",
                "The crawl recorded bounded-scope warnings, so uncrawled pages are unknown rather than missing.",
                [{"page_id": "", "url": "", "field": "warnings", "observed": short_words("; ".join(incomplete_warnings), 35)}],
                "Review the crawl limits and robots availability before relying on gaps.",
                "Rerun with the same URL after addressing the listed warning, if appropriate.",
            )
        )
    http_error_pages = [page for page in pages if int(page.get("status_code") or 0) >= 400]
    if http_error_pages:
        findings.append(
            finding(
                "technical",
                "HTTP error pages captured",
                "high",
                f"{len(http_error_pages)} captured page(s) returned HTTP error status.",
                page_evidence(http_error_pages, "status_code", None),
                "Review the affected public URLs and fix unintended error responses.",
                "Re-scan and confirm the affected URLs return expected public HTML status codes.",
            )
        )
    noindex_pages = [page for page in pages if "noindex" in str(page.get("meta_robots", "")).lower()]
    if noindex_pages:
        findings.append(
            finding(
                "technical",
                "Noindex meta robots observed",
                "info",
                f"{len(noindex_pages)} captured page(s) included noindex in raw HTML.",
                page_evidence(noindex_pages, "meta_robots", None),
                "Confirm whether noindex is intentional for those public pages.",
                "Re-scan after any metadata change and verify the raw meta robots value.",
            )
        )
    missing_h1 = [page for page in pages if not page.get("h1")]
    if missing_h1:
        findings.append(
            finding(
                "content",
                "Pages without H1 headings",
                "low",
                f"{len(missing_h1)} captured page(s) lacked an H1 in raw HTML.",
                page_evidence(missing_h1, "h1", "empty"),
                "Add one factual primary heading where the page has visible main content.",
                "Re-scan and confirm the affected pages expose H1 text in raw HTML.",
            )
        )
    canonical_pages = [page for page in pages if page.get("canonical")]
    if canonical_pages:
        findings.append(
            finding(
                "technical",
                "Canonical URLs observed",
                "info",
                f"{len(canonical_pages)} captured page(s) declared canonical URLs in raw HTML.",
                page_evidence(canonical_pages, "canonical", None),
                "Verify canonical targets are intentional; external or query-bearing canonicals are observations, not crawled scope.",
                "Re-scan and compare the canonical field on matching URLs.",
            )
        )
    title_counts: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        title = normalize_space(str(page.get("title") or "")).lower()
        if title:
            title_counts.setdefault(title, []).append(page)
    duplicate_title_pages = [page for group in title_counts.values() if len(group) > 1 for page in group]
    if duplicate_title_pages:
        findings.append(
            finding(
                "content",
                "Duplicate page titles observed",
                "low",
                f"{len(duplicate_title_pages)} captured page(s) shared a title with another captured page.",
                page_evidence(duplicate_title_pages, "title", None),
                "Make titles specific when the pages serve different buyer intents.",
                "Re-scan and compare titles on the matching captured URLs.",
            )
        )
    missing_titles = [page for page in pages if not page.get("title")]
    if missing_titles:
        findings.append(
            finding(
                "content",
                "Pages without HTML title",
                "medium",
                f"{len(missing_titles)} captured page(s) lacked a title element.",
                page_evidence(missing_titles, "title", "empty"),
                "Add concise page titles that identify the page purpose.",
                "Re-scan and confirm each affected page has a nonempty title.",
            )
        )
    missing_descriptions = [page for page in pages if not page.get("meta_description")]
    if missing_descriptions:
        findings.append(
            finding(
                "content",
                "Pages without meta descriptions",
                "low",
                f"{len(missing_descriptions)} captured page(s) lacked a meta description.",
                page_evidence(missing_descriptions, "meta_description", "empty"),
                "Add factual page summaries where the page has a clear buyer-facing purpose.",
                "Re-scan and confirm descriptions are present on the affected pages.",
            )
        )
    jsonld_error_pages = [page for page in pages if page.get("jsonld_errors")]
    if jsonld_error_pages:
        findings.append(
            finding(
                "schema",
                "Invalid JSON-LD observed",
                "medium",
                f"{len(jsonld_error_pages)} captured page(s) had JSON-LD parse errors.",
                page_evidence(jsonld_error_pages, "jsonld_errors", None),
                "Fix malformed JSON-LD before using it as structured evidence.",
                "Validate JSON-LD and re-scan the affected URLs.",
            )
        )
    no_schema = [page for page in pages if not page.get("schema_types")]
    if pages and len(no_schema) == len(pages):
        findings.append(
            finding(
                "schema",
                "No JSON-LD schema types captured",
                "info",
                "No captured page exposed JSON-LD schema types in raw HTML.",
                page_evidence(no_schema[:3], "schema_types", "empty"),
                "Consider adding truthful schema only where it matches visible page facts.",
                "Re-scan and verify schema types appear in raw HTML.",
            )
        )
    server_error_pages = [page for page in pages if int(page.get("status_code") or 0) >= 500]
    if server_error_pages:
        findings.append(
            finding(
                "technical",
                "Server error responses (5xx) observed",
                "critical",
                f"{len(server_error_pages)} captured page(s) returned a 5xx server error.",
                page_evidence(server_error_pages, "status_code", None),
                "Investigate server logs and fix underlying runtime errors causing 5xx responses.",
                "Re-scan and verify the affected URLs return 200 OK responses.",
            )
        )
    blocked_pages = [page for page in pages if page.get("is_bot_blocked") or int(page.get("status_code") or 0) in {403, 429}]
    if blocked_pages:
        findings.append(
            finding(
                "technical",
                "Crawler was blocked or rate limited",
                "high",
                f"{len(blocked_pages)} captured page(s) returned bot challenge, 403, or 429 responses.",
                page_evidence(blocked_pages, "status_code", None),
                "Allowlist the crawler user agent or configure crawler access in your WAF/CDN.",
                "Re-scan and confirm pages are reachable without access challenges.",
            )
        )
    status_by_url = {page.get("url"): int(page.get("status_code") or 0) for page in pages if page.get("url")}
    status_by_key = {url_key(page.get("url", "")): int(page.get("status_code") or 0) for page in pages if page.get("url")}
    broken_link_pages: list[dict[str, Any]] = []
    broken_link_evidence: list[dict[str, Any]] = []
    for page in pages:
        page_broken = []
        for target in page.get("internal_links", []):
            target_status = status_by_url.get(target) or status_by_key.get(url_key(target), 0)
            if target_status >= 400:
                page_broken.append((target, target_status))
        if page_broken:
            broken_link_pages.append(page)
            for target, code in page_broken[:3]:
                broken_link_evidence.append({
                    "page_id": page.get("id", ""),
                    "url": page.get("url", ""),
                    "field": "internal_links",
                    "observed": f"Links to {target} (HTTP {code})",
                })
    if broken_link_evidence:
        findings.append(
            finding(
                "technical",
                "Broken internal links observed",
                "high",
                f"{len(broken_link_pages)} captured page(s) link to internal URLs returning error status.",
                broken_link_evidence,
                "Update broken links to point to valid destination URLs or remove obsolete links.",
                "Re-scan and confirm internal links return successful HTTP responses.",
            )
        )
    js_rendering_pages = [page for page in pages if page.get("is_js_rendering_suspected")]
    if js_rendering_pages:
        findings.append(
            finding(
                "technical",
                "JavaScript rendering suspected on client-side container pages",
                "medium",
                f"{len(js_rendering_pages)} captured page(s) appear to require client-side JavaScript execution.",
                page_evidence(js_rendering_pages, "word_count", None),
                "Implement server-side rendering or static pre-rendering so crawlers can index content.",
                "Re-scan and verify static HTML contains readable text and links.",
            )
        )
    multiple_h1_pages = [page for page in pages if len(page.get("h1", [])) > 1]
    if multiple_h1_pages:
        findings.append(
            finding(
                "content",
                "Multiple H1 headings observed",
                "low",
                f"{len(multiple_h1_pages)} captured page(s) have more than one H1 heading.",
                page_evidence(multiple_h1_pages, "h1", None),
                "Retain one primary H1 heading per page and demote secondary headings to H2 or H3.",
                "Re-scan and verify each page has at most one H1 heading.",
            )
        )
    missing_alt_pages = [page for page in pages if int(page.get("images_missing_alt_count") or 0) > 0]
    if missing_alt_pages:
        findings.append(
            finding(
                "content",
                "Images missing alt text observed",
                "low",
                f"{len(missing_alt_pages)} captured page(s) contain images without alt attributes.",
                page_evidence(missing_alt_pages, "images_missing_alt_count", None),
                "Add descriptive alt text to images to improve accessibility and image search indexing.",
                "Re-scan and confirm all content images include descriptive alt text.",
            )
        )
    desc_counts: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        desc = normalize_space(str(page.get("meta_description") or "")).lower()
        if len(desc) > 10:
            desc_counts.setdefault(desc, []).append(page)
    duplicate_desc_pages = [page for group in desc_counts.values() if len(group) > 1 for page in group]
    if duplicate_desc_pages:
        findings.append(
            finding(
                "content",
                "Duplicate meta descriptions observed",
                "low",
                f"{len(duplicate_desc_pages)} captured page(s) share identical meta descriptions.",
                page_evidence(duplicate_desc_pages, "meta_description", None),
                "Write unique, compelling meta descriptions tailored to each page's specific topic.",
                "Re-scan and verify each page has a unique meta description.",
            )
        )
    content_counts: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        chash = page.get("content_hash")
        words = int(page.get("word_count") or 0)
        if chash and words >= 20:
            content_counts.setdefault(chash, []).append(page)
    duplicate_content_pages = [page for group in content_counts.values() if len(group) > 1 for page in group]
    if duplicate_content_pages:
        findings.append(
            finding(
                "content",
                "Duplicate page content observed",
                "medium",
                f"{len(duplicate_content_pages)} captured page(s) serve identical visible text across different URLs.",
                page_evidence(duplicate_content_pages, "content_hash", None),
                "Consolidate duplicate pages using 301 redirects or specify rel=canonical to the preferred version.",
                "Re-scan and confirm unique URLs serve distinct content.",
            )
        )
    long_title_pages = [page for page in pages if len(str(page.get("title") or "")) > 60]
    if long_title_pages:
        findings.append(
            finding(
                "content",
                "Page titles exceed recommended length",
                "info",
                f"{len(long_title_pages)} captured page(s) have titles exceeding 60 characters.",
                page_evidence(long_title_pages, "title", None),
                "Shorten titles to roughly 50-60 characters so search results do not truncate them.",
                "Re-scan and verify titles are within recommended character limits.",
            )
        )
    short_title_pages = [page for page in pages if 0 < len(str(page.get("title") or "").strip()) < 10]
    if short_title_pages:
        findings.append(
            finding(
                "content",
                "Page titles shorter than recommended length",
                "info",
                f"{len(short_title_pages)} captured page(s) have titles shorter than 10 characters.",
                page_evidence(short_title_pages, "title", None),
                "Expand brief titles into descriptive summaries (30-60 characters) stating page purpose.",
                "Re-scan and verify titles adequately describe each page.",
            )
        )
    long_desc_pages = [page for page in pages if len(str(page.get("meta_description") or "")) > 160]
    if long_desc_pages:
        findings.append(
            finding(
                "content",
                "Meta descriptions exceed recommended length",
                "info",
                f"{len(long_desc_pages)} captured page(s) have meta descriptions exceeding 160 characters.",
                page_evidence(long_desc_pages, "meta_description", None),
                "Trim meta descriptions to 70-160 characters to prevent snippet truncation.",
                "Re-scan and confirm meta descriptions fit standard search snippet lengths.",
            )
        )
    short_desc_pages = [page for page in pages if 0 < len(str(page.get("meta_description") or "").strip()) < 70]
    if short_desc_pages:
        findings.append(
            finding(
                "content",
                "Meta descriptions shorter than recommended length",
                "info",
                f"{len(short_desc_pages)} captured page(s) have meta descriptions shorter than 70 characters.",
                page_evidence(short_desc_pages, "meta_description", None),
                "Expand short descriptions to 70-160 characters with relevant context and call to action.",
                "Re-scan and verify descriptions provide sufficient summary detail.",
            )
        )
    skip_pages = [page for page in pages if page.get("heading_skips")]
    if skip_pages:
        findings.append(
            finding(
                "content",
                "Heading hierarchy order skips observed",
                "info",
                f"{len(skip_pages)} captured page(s) skip heading levels (e.g. H1 followed directly by H3).",
                page_evidence(skip_pages, "heading_skips", None),
                "Restructure headings to descend incrementally (H1 -> H2 -> H3) for semantic clarity.",
                "Re-scan and verify heading levels follow sequential hierarchy.",
            )
        )
    first_image_missing_alt_pages = [page for page in pages if page.get("first_image_missing_alt")]
    if first_image_missing_alt_pages:
        findings.append(
            finding(
                "content",
                "First image in document missing alt attribute",
                "low",
                f"{len(first_image_missing_alt_pages)} captured page(s) have a first <img> element without an alt attribute.",
                page_evidence(first_image_missing_alt_pages, "first_image_missing_alt", True),
                "Add a descriptive alt attribute to the primary content image (or alt=\"\" if decorative).",
                "Re-scan and confirm the first image includes an appropriate alt attribute.",
            )
        )
    redundant_slug_pages = [page for page in pages if page.get("redundant_url_segments")]
    if redundant_slug_pages:
        findings.append(
            finding(
                "technical",
                "Redundant words repeated across URL path segments",
                "info",
                f"{len(redundant_slug_pages)} captured URL(s) repeat non-trivial words across adjacent path segments (e.g. /topic/topic-detail/).",
                page_evidence(redundant_slug_pages, "redundant_url_segments", None),
                "Prefer concise, non-repeating URL path segments on new routes (preserve live URLs with 301 redirects only if consolidating).",
                "Re-scan and confirm new or updated routes avoid repeating parent folder words in child slugs.",
            )
        )
    citation_dump_pages = [page for page in pages if int(page.get("numbered_citation_links") or 0) >= 3]
    if citation_dump_pages:
        findings.append(
            finding(
                "content",
                "Numbered footnote citation jump-links observed",
                "info",
                f"{len(citation_dump_pages)} captured page(s) use 3+ bracketed numeric footnote jump-links ([1], [2], [3]) instead of inline named-entity attribution.",
                page_evidence(citation_dump_pages, "numbered_citation_links", None),
                "Cite named institutions, journals, or official sources inline inside the supporting passage rather than relying solely on bottom footnote jumps.",
                "Re-scan and verify key claims carry inline named-entity citations in the supporting paragraph.",
            )
        )
    first_word_link_pages = [page for page in pages if int(page.get("first_word_heading_link_count") or 0) > 0]
    if first_word_link_pages:
        findings.append(
            finding(
                "content",
                "Opening paragraph after heading begins with a link",
                "info",
                f"{len(first_word_link_pages)} captured page(s) place an anchor tag at the very first word of a paragraph immediately following an H1 or H2.",
                page_evidence(first_word_link_pages, "first_word_heading_link_count", None),
                "Define the section's entity and deliver the core predicate answer first, then place internal links later in the passage with surrounding annotation text.",
                "Re-scan and confirm opening subordinate sentences under H1/H2 lead with the entity and direct answer before linking out.",
            )
        )
    placeholder_pages = [page for page in pages if page.get("placeholder_text_matches")]
    if placeholder_pages:
        findings.append(
            finding(
                "content",
                "Placeholder text observed",
                "medium",
                f"{len(placeholder_pages)} captured page(s) contain placeholder copy (lorem ipsum).",
                page_evidence(placeholder_pages, "placeholder_text_matches", None),
                "Replace leftover placeholder copy with real, verified content or remove/noindex unfinished pages.",
                "Re-scan and verify no placeholder markers remain in captured page text.",
            )
        )
    utility_path_re = re.compile(r"^/(?:login|signin|sign-in|checkout|admin)(?:/|$)", re.I)
    staging_host_re = re.compile(r"^(?:staging|stage|dev|preview)\.", re.I)
    indexable_utility_pages = []
    for page in pages:
        if int(page.get("status_code") or 0) != 200:
            continue
        parsed_url = urllib.parse.urlparse(str(page.get("url") or ""))
        path_val = parsed_url.path or "/"
        host_val = parsed_url.hostname or ""
        if not (utility_path_re.match(path_val) or staging_host_re.match(host_val)):
            continue
        robots_tokens = {
            token.strip().lower()
            for token in re.split(r"[,\s]+", str(page.get("meta_robots") or ""))
            if token.strip()
        }
        if "noindex" in robots_tokens or "none" in robots_tokens:
            continue
        indexable_utility_pages.append(page)
    if indexable_utility_pages:
        findings.append(
            finding(
                "technical",
                "Utility or staging pages lack meta noindex",
                "medium",
                f"{len(indexable_utility_pages)} captured auth, checkout, admin, or staging URL(s) returned HTTP 200 without meta robots noindex/none (HTTP X-Robots-Tag headers are not evaluated by raw HTML capture).",
                page_evidence(indexable_utility_pages, "meta_robots", "missing noindex"),
                "Verify whether X-Robots-Tag: noindex is sent; otherwise add meta robots noindex or require authentication. Avoid combining robots.txt disallow with noindex, because blocking crawlers prevents them from seeing noindex.",
                "Re-scan and confirm utility or staging routes carry meta noindex/none, X-Robots-Tag: noindex, or authentication protection.",
            )
        )
    if len(pages) > 1:
        dead_end_pages = [page for page in pages if int(page.get("status_code") or 0) == 200 and int(page.get("word_count") or 0) >= 20 and not page.get("internal_links")]
        if dead_end_pages:
            findings.append(
                finding(
                    "technical",
                    "Pages without outgoing internal links observed",
                    "info",
                    f"{len(dead_end_pages)} captured page(s) have no outgoing internal links (dead ends).",
                    page_evidence(dead_end_pages, "internal_link_count", 0),
                    "Add internal navigation or contextual links so users and crawlers can continue exploring.",
                    "Re-scan and confirm pages link to relevant related pages or parent categories.",
                )
            )
    sitemap_keys = sitemap_discovered_keys or set()

    def _is_noindex(page: dict[str, Any]) -> bool:
        tokens = {
            token.strip().lower()
            for token in re.split(r"[,\s]+", str(page.get("meta_robots") or ""))
            if token.strip()
        }
        return "noindex" in tokens or "none" in tokens

    if sitemap_keys:
        sitemap_noindex_pages = [
            page for page in pages
            if url_key(str(page.get("url") or "")) in sitemap_keys and _is_noindex(page)
        ]
        if sitemap_noindex_pages:
            findings.append(
                finding(
                    "technical",
                    "Sitemap URLs marked noindex",
                    "high",
                    f"{len(sitemap_noindex_pages)} sitemap-listed page(s) carry meta robots noindex/none.",
                    page_evidence(sitemap_noindex_pages, "meta_robots", None),
                    "Remove intentionally non-indexable pages (e.g., thank-you or utility pages) from sitemap.xml, or remove noindex if they should rank.",
                    "Re-scan and confirm zero sitemap-listed URLs declare meta robots noindex/none.",
                )
            )
        sitemap_canonical_mismatch = []
        for page in pages:
            p_url = str(page.get("url") or "")
            canon = str(page.get("canonical") or "")
            if (
                int(page.get("status_code") or 0) == 200
                and url_key(p_url) in sitemap_keys
                and canon
                and url_key(canon) != url_key(p_url)
            ):
                sitemap_canonical_mismatch.append(page)
        if sitemap_canonical_mismatch:
            findings.append(
                finding(
                    "technical",
                    "Sitemap URLs canonicalize elsewhere",
                    "medium",
                    f"{len(sitemap_canonical_mismatch)} sitemap-listed page(s) declare a canonical URL pointing to a different page.",
                    page_evidence(sitemap_canonical_mismatch, "canonical", None),
                    "Either give each sitemap URL a self-referencing canonical or remove non-canonical URLs from sitemap.xml.",
                    "Re-scan and confirm every sitemap URL canonicalizes to itself.",
                )
            )

    indexable_ok_pages = [
        page for page in pages
        if int(page.get("status_code") or 0) == 200 and not _is_noindex(page)
    ]
    if indexable_ok_pages:
        svg_og_pages = []
        missing_og_pages = []
        for page in indexable_ok_pages:
            og = str(page.get("og_image") or "").strip()
            if not og:
                missing_og_pages.append(page)
            elif urllib.parse.urlparse(og).path.lower().endswith(".svg"):
                svg_og_pages.append(page)
        if svg_og_pages:
            findings.append(
                finding(
                    "social",
                    "Non-raster SVG og:image observed",
                    "medium",
                    f"{len(svg_og_pages)} indexable page(s) use an SVG og:image, which many social platforms ignore.",
                    page_evidence(svg_og_pages, "og_image", None),
                    "Replace SVG og:image with a raster 1200x630 PNG or JPEG image.",
                    "Re-scan and confirm og:image points to a raster PNG/JPEG URL.",
                )
            )
        if missing_og_pages:
            findings.append(
                finding(
                    "social",
                    "Pages missing og:image metadata",
                    "low",
                    f"{len(missing_og_pages)} indexable page(s) lack og:image metadata for social previews.",
                    page_evidence(missing_og_pages, "og_image", "missing"),
                    "Add a shared 1200x630 PNG/JPEG og:image (and ensure route metadata overrides do not drop it).",
                    "Re-scan and confirm indexable pages expose a raster og:image tag.",
                )
            )

    search_action_pages = [
        page for page in pages
        if page.get("has_search_action") or "SearchAction" in (page.get("schema_types") or [])
    ]
    if search_action_pages:
        findings.append(
            finding(
                "schema",
                "Retired SearchAction schema observed",
                "low",
                f"{len(search_action_pages)} page(s) emit JSON-LD SearchAction (retired Sitelinks Search Box feature).",
                page_evidence(search_action_pages, "schema_types", "SearchAction"),
                "Remove retired SearchAction / potentialAction markup from WebSite JSON-LD.",
                "Re-scan and confirm SearchAction no longer appears in JSON-LD.",
            )
        )

    utility_thin_exempt_re = re.compile(
        r"^/(?:privacy|privacy-policy|terms|terms-and-conditions|sms-terms|sms-consent|california-privacy|your-privacy-choices|contact|about|thank-you|login|signin|sign-in|signup|sign-up|logout|account|admin|checkout|cart|llm-info)(?:/|$)",
        re.I,
    )
    thin_pages = [
        page for page in indexable_ok_pages
        if not page.get("is_js_rendering_suspected")
        and 0 < int(page.get("word_count") or 0) < 300
        and not utility_thin_exempt_re.match(urllib.parse.urlparse(str(page.get("url") or "")).path or "/")
    ]
    if thin_pages:
        findings.append(
            finding(
                "content",
                "Thin indexable pages observed (<300 words)",
                "low",
                f"{len(thin_pages)} indexable page(s) contain fewer than 300 words in raw HTML.",
                page_evidence(thin_pages, "word_count", None),
                "Expand high-intent pages with concrete examples, limits, FAQs, or combine overlapping thin pages.",
                "Re-scan and confirm priority indexable pages meet topical depth expectations.",
            )
        )
    return findings


def finding(
    category: str,
    title: str,
    severity: str,
    summary: str,
    evidence: list[dict[str, str]],
    proposed_action: str,
    verification_plan: str,
) -> dict[str, Any]:
    return {
        "id": new_id("find"),
        "category": category,
        "title": title,
        "severity": severity,
        "status": "verified_observation",
        "summary": summary,
        "evidence": evidence[:8],
        "proposed_action": proposed_action,
        "verification_plan": verification_plan,
        "impact_status": "unmeasured",
    }


def page_evidence(pages: list[dict[str, Any]], field: str, observed: Any) -> list[dict[str, str]]:
    return [
        {
            "page_id": page.get("id", ""),
            "url": page.get("url", ""),
            "field": field,
            "observed": short_words(str(observed if observed is not None else page.get(field, "")), 24),
        }
        for page in pages[:6]
    ]


def build_buyer_questions(pages: list[dict[str, Any]], start_url: str) -> list[dict[str, Any]]:
    if not pages:
        return []
    from recommendations import build_scan_recommendations

    scan = {
        "id": "",
        "url": start_url,
        "completed_at": "",
        "updated_at": "",
        "created_at": "",
        "pages": public_page_records(pages),
        "findings": [],
        "link_graph": unknown_link_graph("not_available_during_question_generation"),
    }
    hint = infer_project_hint(start_url, pages)
    project = {"domain": hint.get("domain", ""), "brand": hint.get("brand", "")}
    recommendations = build_scan_recommendations(scan, project)
    questions: list[dict[str, Any]] = []
    for item in recommendations.get("investigations", [])[:4]:
        evidence_urls = [evidence.get("url", "") for evidence in item.get("evidence", []) if evidence.get("url")]
        questions.append(
            {
                "question": item.get("question", ""),
                "rationale": f"{item.get('reason', '')} Evidence: {item.get('topic_basis', 'unknown')}.",
                "evidence_urls": list(dict.fromkeys(evidence_urls)),
            }
        )
    return [question for question in questions if question.get("question")]


def roles_for_scan(status: str, pages: list[dict[str, Any]] | None = None) -> list[dict[str, str]]:
    pages = pages or []
    schema_pages = [page for page in pages if page.get("schema_types") or page.get("jsonld_errors")]
    schema_summary = (
        f"Checked structured data in raw HTML; {len(schema_pages)} page(s) exposed schema types or JSON-LD errors."
        if pages
        else "Skipped schema verification because no public HTML pages were captured."
    )
    return [
        {"role": "Technical Auditor", "status": status, "summary": "Checked bounded public GET coverage, robots policy, HTTP status, canonical and robots metadata."},
        {"role": "Content Auditor", "status": status, "summary": "Extracted raw HTML titles, descriptions, headings and short text excerpts."},
        {"role": "Schema Verifier", "status": status, "summary": schema_summary},
    ]


def compare_scans(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    previous_pages = {page.get("url"): page for page in previous.get("pages", []) if page.get("url")}
    current_pages = {page.get("url"): page for page in current.get("pages", []) if page.get("url")}
    items: list[dict[str, Any]] = []
    fields = ["status_code", "title", "meta_description", "canonical", "meta_robots", "h1", "h2", "schema_types", "content_hash"]
    for url, current_page in current_pages.items():
        previous_page = previous_pages.get(url)
        if not previous_page:
            continue
        for field in fields:
            if field not in previous_page or field not in current_page:
                continue
            before = previous_page.get(field)
            after = current_page.get(field)
            if before is None or after is None:
                continue
            if before != after:
                items.append({"url": url, "field": field, "before": before, "after": after})
    return {
        "baseline_id": previous.get("id"),
        "pages_compared": len(set(previous_pages) & set(current_pages)),
        "items": items[:200],
    }
