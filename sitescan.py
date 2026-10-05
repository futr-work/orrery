from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import re
import time
import urllib.parse
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable

from providers import fetch_public_document, normalize_space, strip_html


DEFAULT_MAX_PAGES = 10
DEFAULT_MAX_REQUESTS = 24
DEFAULT_MAX_SECONDS = 60
HARD_MAX_PAGES = 20
HARD_MAX_REQUESTS = 60
HARD_MAX_SECONDS = 180
MAX_QUEUE_URLS = 120
MAX_LINKS_PER_PAGE = 80
MAX_SITEMAPS = 2
MAX_XML_CHARS = 220_000
MAX_HTML_CHARS = 260_000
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


@dataclass
class RobotsGroup:
    agents: list[str]
    rules: list[tuple[str, str]]


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id(prefix: str) -> str:
    return f"{prefix}_{hashlib.sha256(f'{prefix}:{time.time_ns()}'.encode()).hexdigest()[:16]}"


def normalize_scan_url(value: str) -> str:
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
    return urllib.parse.urlunparse((parsed.scheme, netloc, path, "", "", ""))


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
        normalized = normalize_scan_url(url)
    except ValueError:
        return ""
    parsed = urllib.parse.urlparse(normalized)
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))


def short_words(value: str, limit: int = 35) -> str:
    words = re.findall(r"\S+", normalize_space(value))
    out = " ".join(words[:limit])
    if len(words) > limit:
        out += " ..."
    return out


class PageHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self.links: list[dict[str, str]] = []
        self.anchors: list[str] = []
        self.h1: list[str] = []
        self.h2: list[str] = []
        self.scripts: list[str] = []
        self._capture: str | None = None
        self._script_type = ""
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key.lower(): (value or "") for key, value in attrs}
        lower = tag.lower()
        if lower == "title":
            self._capture = "title"
            self._buffer = []
        elif lower in {"h1", "h2"}:
            self._capture = lower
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
            self.anchors.append(attr["href"])

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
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


def extract_links(
    raw_html: str,
    base_url: str,
    allowed_hosts: set[str],
    allowed_ports: set[int],
    anchors: list[str] | None = None,
) -> list[str]:
    links: list[str] = []
    seen: set[str] = set()
    hrefs = anchors if anchors is not None else [
        html.unescape(match.group(1)).strip()
        for match in re.finditer(r"""(?is)<a\b[^>]*\bhref=["']([^"']+)["']""", raw_html[:MAX_HTML_CHARS])
    ]
    for href in hrefs:
        normalized = normalize_candidate_url(href, base_url, allowed_hosts, allowed_ports)
        if normalized and normalized not in seen:
            links.append(normalized)
            seen.add(normalized)
        if len(links) >= MAX_LINKS_PER_PAGE:
            break
    return links


def normalize_candidate_url(href: str, base_url: str, allowed_hosts: set[str], allowed_ports: set[int] | None = None) -> str:
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return ""
    absolute = urllib.parse.urljoin(base_url, href)
    if urllib.parse.urlparse(absolute).query:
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
    if urllib.parse.urlparse(absolute).query:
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
    return RobotsRules(True, selected, selected, sitemaps[:MAX_SITEMAPS], "available")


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
        self.fetcher = fetcher or fetch_public_document

    def scan(
        self,
        url: str,
        limits: dict[str, Any] | None,
        update: Callable[[dict[str, Any]], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        limits = limits or {}
        start_url = normalize_scan_url(url)
        parsed_start = urllib.parse.urlparse(start_url)
        allowed_hosts = same_site_hosts(parsed_start.hostname or "")
        allowed_ports = allowed_ports_for_seed(parsed_start)
        max_pages = clamp_limit(limits.get("max_pages"), DEFAULT_MAX_PAGES, HARD_MAX_PAGES)
        max_requests = clamp_limit(limits.get("max_requests"), DEFAULT_MAX_REQUESTS, HARD_MAX_REQUESTS)
        max_seconds = clamp_limit(limits.get("max_seconds"), DEFAULT_MAX_SECONDS, HARD_MAX_SECONDS)
        started = time.monotonic()
        requests = 0
        warnings: list[str] = [RAW_HTML_SCOPE_WARNING]
        resources: list[dict[str, Any]] = []
        pages: list[dict[str, Any]] = []
        seen: set[str] = set()
        queue: list[str] = [start_url]
        stopping_reason: str | None = None
        status = "running"

        result = self.empty_result(start_url, max_pages, max_requests, max_seconds)

        def elapsed() -> float:
            return max(0.0, time.monotonic() - started)

        def progress() -> dict[str, Any]:
            return {
                "pages_scanned": len(pages),
                "requests": requests,
                "elapsed_seconds": round(elapsed(), 3),
            }

        def publish() -> None:
            nonlocal result
            public_pages = public_page_records(pages)
            result.update(
                {
                    "updated_at": utc_now(),
                    "progress": progress(),
                    "pages": public_pages,
                    "resources": list(resources),
                    "warnings": list(warnings),
                    "project_hint": infer_project_hint(start_url, pages),
                    "roles": roles_for_scan(status, pages),
                }
            )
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
            normalized = normalize_scan_url(request_url)
            parsed = urllib.parse.urlparse(normalized)
            if parsed.hostname not in allowed_hosts or not port_allowed(parsed, allowed_ports):
                raise ScanStopped("redirect_out_of_scope")
            if robots_rules is not None and path_disallowed(parsed.path or "/", robots_rules.rules):
                raise ScanStopped("robots_disallow")
            if requests >= max_requests:
                raise ScanStopped("request_limit")
            requests += 1
            return remaining_timeout()

        try:
            robots = self.fetch_robots(start_url, admit_request, remaining_timeout())
            resources.append({"type": "robots", "url": robots_url_for(start_url), "status": robots.status})
            if robots.warning:
                warnings.append(robots.warning)
            if not robots.allowed:
                raise ScanStopped("robots_unavailable")
            if path_disallowed(parsed_start.path or "/", robots.rules):
                warnings.append("Robots rules disallow the submitted path.")
                raise ScanStopped("robots_disallow")
            for sitemap_url in robots.sitemaps[:MAX_SITEMAPS]:
                self.collect_sitemap_urls(
                    sitemap_url,
                    lambda request_url: admit_request(request_url, robots),
                    allowed_hosts,
                    allowed_ports,
                    queue,
                    resources,
                    warnings,
                    timeout_seconds=remaining_timeout(),
                )
            if not robots.sitemaps:
                self.collect_sitemap_urls(
                    urllib.parse.urljoin(start_url, "/sitemap.xml"),
                    lambda request_url: admit_request(request_url, robots),
                    allowed_hosts,
                    allowed_ports,
                    queue,
                    resources,
                    warnings,
                    optional=True,
                    timeout_seconds=remaining_timeout(),
                )

            while queue and len(pages) < max_pages:
                if cancelled and cancelled():
                    raise ScanStopped("cancelled", "cancelled")
                if elapsed() > max_seconds:
                    raise ScanStopped("time_limit")
                current = queue.pop(0)
                key = url_key(current)
                if not key or key in seen:
                    continue
                seen.add(key)
                parsed = urllib.parse.urlparse(current)
                if (
                    parsed.hostname not in allowed_hosts
                    or not port_allowed(parsed, allowed_ports)
                    or parsed.query
                    or SKIP_PATH_RE.search(parsed.path)
                ):
                    continue
                if path_disallowed(parsed.path or "/", robots.rules):
                    warnings.append(f"Robots disallowed {parsed.path or '/'}.")
                    continue
                document = self.fetcher(
                    current,
                    timeout_seconds=remaining_timeout(),
                    max_redirects=3,
                    on_request=lambda request_url: admit_request(request_url, robots),
                )
                final_url = normalize_scan_url(document.get("url", current))
                final_parsed = urllib.parse.urlparse(final_url)
                if final_parsed.hostname not in allowed_hosts or not port_allowed(final_parsed, allowed_ports):
                    warnings.append(f"Redirect left allowed host scope: {current}")
                    continue
                content_type = str(document.get("content_type") or "")
                if "html" not in content_type.lower() and content_type:
                    resources.append({"type": "document", "url": final_url, "status": "non_html", "content_type": content_type})
                    continue
                page = page_from_document(document, final_url, len(pages) + 1, allowed_hosts, allowed_ports)
                pages.append(page)
                for link in page["internal_links"]:
                    if len(queue) >= MAX_QUEUE_URLS:
                        break
                    if url_key(link) not in seen:
                        queue.append(link)
                publish()
            if queue and len(pages) >= max_pages:
                warnings.append("Page limit reached before the crawl queue was exhausted.")
                stopping_reason = "page_limit"
                status = "partial"
            elif requests >= max_requests:
                warnings.append("Request limit reached.")
                stopping_reason = "request_limit"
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

        findings = build_findings(pages, warnings)
        buyer_questions = build_buyer_questions(pages, result["url"])
        public_pages = public_page_records(pages)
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
                "stopping_reason": stopping_reason,
                "project_hint": infer_project_hint(start_url, pages),
            }
        )
        publish()
        return result

    def empty_result(self, url: str, max_pages: int, max_requests: int, max_seconds: int) -> dict[str, Any]:
        now = utc_now()
        return {
            "id": new_id("scan"),
            "url": url,
            "status": "queued",
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
            "collection_mode": "public-html",
            "project_hint": infer_project_hint(url, []),
            "limits": {"max_pages": max_pages, "max_requests": max_requests, "max_seconds": max_seconds},
            "progress": {"pages_scanned": 0, "requests": 0, "elapsed_seconds": 0.0},
            "pages": [],
            "findings": [],
            "buyer_questions": [],
            "resources": [],
            "roles": roles_for_scan("queued"),
            "warnings": [],
            "stopping_reason": None,
            "error": None,
            "changes": None,
        }

    def fetch_robots(self, start_url: str, on_request: Callable[[str], None], timeout_seconds: float = 6.0) -> RobotsRules:
        robots_url = robots_url_for(start_url)
        try:
            document = self.fetcher(robots_url, timeout_seconds=timeout_seconds, max_redirects=2, on_request=on_request)
        except ScanStopped:
            raise
        except Exception:
            return RobotsRules(False, [], [], [], "unavailable", "Robots fetch failed; scan stopped incomplete.")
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
        on_request: Callable[[str], None],
        allowed_hosts: set[str],
        allowed_ports: set[int],
        queue: list[str],
        resources: list[dict[str, Any]],
        warnings: list[str],
        optional: bool = False,
        depth: int = 0,
        timeout_seconds: float = 6.0,
    ) -> None:
        if len([item for item in resources if item.get("type") == "sitemap"]) >= MAX_SITEMAPS:
            return
        try:
            sitemap_url = normalize_scan_url(sitemap_url)
            document = self.fetcher(sitemap_url, timeout_seconds=timeout_seconds, max_redirects=2, on_request=on_request)
        except ScanStopped:
            raise
        except Exception as exc:
            if not optional:
                warnings.append(f"Sitemap fetch failed: {exc.__class__.__name__}.")
            return
        status_code = int(document.get("status_code") or 0)
        resources.append({"type": "sitemap", "url": document.get("url", sitemap_url), "status": f"http_{status_code}"})
        if status_code >= 400:
            return
        xml = str(document.get("html") or document.get("text") or "")[:MAX_XML_CHARS]
        if "<sitemapindex" in xml.lower() and depth < 1:
            for loc in re.findall(r"(?is)<loc[^>]*>(.*?)</loc>", xml)[:8]:
                if len([item for item in resources if item.get("type") == "sitemap"]) >= MAX_SITEMAPS:
                    break
                child = normalize_resource_url(strip_html(loc), sitemap_url, allowed_hosts, allowed_ports)
                if child:
                    self.collect_sitemap_urls(
                        child,
                        on_request,
                        allowed_hosts,
                        allowed_ports,
                        queue,
                        resources,
                        warnings,
                        optional=True,
                        depth=depth + 1,
                        timeout_seconds=timeout_seconds,
                    )
                    break
            return
        for loc in re.findall(r"(?is)<loc[^>]*>(.*?)</loc>", xml)[:80]:
            normalized = normalize_candidate_url(strip_html(loc), sitemap_url, allowed_hosts, allowed_ports)
            if normalized and normalized not in queue:
                queue.append(normalized)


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
    raw_html = str(document.get("html") or "")[:MAX_HTML_CHARS]
    text = strip_html(raw_html)
    parsed = parse_html(raw_html)
    title = parsed.title_parts[0] if parsed.title_parts else ""
    canonical_raw = ""
    for link in parsed.links:
        rel_tokens = link.get("rel", "").lower().split()
        if "canonical" in rel_tokens:
            canonical_raw = link.get("href", "")
            break
    canonical = canonical_observation(canonical_raw, final_url) if canonical_raw else ""
    types, jsonld_errors = schema_types_from_scripts(parsed.scripts)
    links = extract_links(raw_html, final_url, allowed_hosts, allowed_ports or {80, 443}, parsed.anchors)
    return {
        "id": f"page_{index:03d}",
        "url": final_url,
        "status_code": int(document.get("status_code") or 0),
        "collected_at": utc_now(),
        "title": title[:220],
        "meta_description": parsed.meta.get("description", "")[:360],
        "canonical": canonical,
        "meta_robots": parsed.meta.get("robots", "")[:180],
        "h1": parsed.h1[:8],
        "h2": parsed.h2[:12],
        "schema_types": types,
        "jsonld_errors": jsonld_errors,
        "word_count": len(re.findall(r"\b\w+\b", text)),
        "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        "text_excerpt": short_words(text, 45),
        "internal_links": links[:MAX_LINKS_PER_PAGE],
        "content_type": str(document.get("content_type") or ""),
        "raw_html_only": True,
        "_raw_html": raw_html,
    }


def public_page_records(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: value for key, value in page.items() if key != "_raw_html"} for page in pages]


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


def build_findings(pages: list[dict[str, Any]], warnings: list[str]) -> list[dict[str, Any]]:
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
    home = pages[0]
    hint = infer_project_hint(start_url, pages)
    topic = page_purpose(home, hint.get("brand", ""))
    urls = [home.get("url", start_url)]
    questions = [
        {
            "question": f"What customer purpose do sites for {topic} serve?",
            "rationale": "Grounded in the captured homepage description and page purpose, with brand terms removed where possible.",
            "evidence_urls": urls,
        },
        {
            "question": f"What should customers compare before requesting {topic}?",
            "rationale": "Grounded in the captured public HTML; suggested as a research prompt, not an observed answer-engine result.",
            "evidence_urls": urls,
        },
        {
            "question": f"What privacy or contact details should customers review before using {topic}?",
            "rationale": "Grounded in the page purpose and useful for a quote/request flow; no live model or ranking claim is implied.",
            "evidence_urls": urls,
        },
    ]
    if not topic or topic == "this website":
        questions.append(
            {
                "question": f"What is {hint.get('brand') or 'this site'} best known for?",
                "rationale": "Brand fallback used because the scan did not capture a clear non-brand page purpose.",
                "evidence_urls": urls,
            }
        )
    return questions[:4]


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
