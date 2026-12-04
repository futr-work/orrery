from __future__ import annotations

import html
import gzip
import io
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import http.client
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


MODEL_NAME = "gpt-4.1-mini"
MODEL_INPUT_USD_PER_MILLION = 0.40
MODEL_OUTPUT_USD_PER_MILLION = 1.60
WEB_SEARCH_USD_PER_CALL = 0.01
WEB_SEARCH_FIXED_INPUT_TOKENS = 8000
PROVIDER_REQUEST_RESERVATION_USD = 0.08

MAX_PROMPT_BYTES = 12_000
MAX_SOURCE_BYTES = 220_000
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024
MAX_SOURCE_TEXT_CHARS = 12_000
MAX_EXCERPT_CHARS = 360
MAX_OUTPUT_TOKENS = 700
MAX_COORDINATOR_OUTPUT_TOKENS = 220
COORDINATOR_ALLOWED_ACTIONS = {"answer_followup", "inspect_owned", "stop"}


@dataclass(frozen=True)
class CorpusSource:
    url: str
    title: str
    text: str
    kind: str
    scenario: str


def now_ms() -> int:
    return int(time.time() * 1000)


def strip_html(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    return normalize_space(raw)


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def first_words(value: str, limit: int) -> str:
    words = re.findall(r"\S+", normalize_space(value))
    result = " ".join(words[:limit])
    if len(words) > limit:
        result += " ..."
    return result


def canonical_host(value: str) -> str:
    value = (value or "").strip().lower()
    if not value:
        return ""
    parsed = urllib.parse.urlparse(value if "://" in value else f"https://{value}")
    host = parsed.hostname or value.split("/")[0]
    return host.rstrip(".").lower()


def url_host(url: str) -> str:
    return canonical_host(url)


def host_matches_domain(host: str, domain: str) -> bool:
    host = canonical_host(host)
    domain = canonical_host(domain)
    return bool(host and domain and (host == domain or host.endswith(f".{domain}")))


def url_matches_domain(url: str, domain: str) -> bool:
    return host_matches_domain(url_host(url), domain)


def excerpt(text: str, terms: list[str] | None = None, limit: int = MAX_EXCERPT_CHARS) -> str:
    cleaned = normalize_space(text)
    if not cleaned:
        return ""
    start = 0
    lowered = cleaned.lower()
    for term in terms or []:
        term = term.lower().strip()
        if len(term) < 3:
            continue
        index = lowered.find(term)
        if index >= 0:
            start = max(0, index - 80)
            break
    snippet = cleaned[start : start + limit].strip()
    if start > 0:
        snippet = "... " + snippet
    if start + limit < len(cleaned):
        snippet += " ..."
    return snippet


def tokenize(value: str) -> set[str]:
    stop = {
        "about",
        "after",
        "also",
        "and",
        "are",
        "best",
        "can",
        "for",
        "from",
        "how",
        "into",
        "near",
        "our",
        "the",
        "their",
        "this",
        "use",
        "what",
        "when",
        "where",
        "with",
        "would",
    }
    return {t for t in re.findall(r"[a-z0-9]{3,}", value.lower()) if t not in stop}


def estimate_openai_cost(input_tokens: int, output_tokens: int, web_search_calls: int) -> float:
    input_cost = input_tokens * MODEL_INPUT_USD_PER_MILLION / 1_000_000
    output_cost = output_tokens * MODEL_OUTPUT_USD_PER_MILLION / 1_000_000
    search_tokens = web_search_calls * WEB_SEARCH_FIXED_INPUT_TOKENS
    search_token_cost = search_tokens * MODEL_INPUT_USD_PER_MILLION / 1_000_000
    search_call_cost = web_search_calls * WEB_SEARCH_USD_PER_CALL
    return round(input_cost + output_cost + search_token_cost + search_call_cost, 6)


class SandboxCorpus:
    def __init__(self) -> None:
        self.sources = [
            CorpusSource(
                "https://northstarledger.example/product",
                "Northstar Ledger cashflow workspace",
                "Northstar Ledger is a fictional cashflow workspace for small operations teams. "
                "It combines payable reminders, weekly forecast notes, invoice aging, and owner "
                "review queues. The product is strongest for service firms that want lightweight "
                "cash visibility without adopting an enterprise finance suite.",
                "owned",
                "software",
            ),
            CorpusSource(
                "https://cairnbooks.example/blog/cashflow-tools",
                "Cashflow tools for calm operators",
                "Cairn Books compared fictional tools for cashflow planning. Northstar Ledger was "
                "listed for invoice aging and weekly forecast notes. BeaconFloat was described as "
                "a stronger fit for companies that require bank-feed reconciliation.",
                "third-party",
                "software",
            ),
            CorpusSource(
                "https://beaconfloat.example",
                "BeaconFloat finance cockpit",
                "BeaconFloat is a fictional competitor focused on bank-feed reconciliation, finance "
                "dashboards, and accountant exports. It appears in buying guides when users ask for "
                "cashflow software with automated transaction matching.",
                "competitor",
                "software",
            ),
            CorpusSource(
                "https://cascadiapackworks.example/atlas",
                "Cascadia Packworks Atlas shell",
                "Cascadia Packworks makes the fictional Atlas shell, a packable commuter jacket with "
                "ripstop nylon, sealed shoulder seams, a two-way zipper, reflective cuff tabs, and "
                "a low-bulk hood that fits under a bicycle helmet.",
                "owned",
                "product",
            ),
            CorpusSource(
                "https://gearplain.example/reviews/commuter-shells",
                "Commuter shells with real-world pockets",
                "Gearplain reviewed fictional commuter rain shells. The Atlas shell earned praise for "
                "reflective cuff tabs and a helmet-compatible hood. RidgeTrace was rated higher for "
                "heavy rain because its fabric was thicker and less packable.",
                "third-party",
                "product",
            ),
            CorpusSource(
                "https://ridgetrace.example/stormline",
                "RidgeTrace Stormline jacket",
                "RidgeTrace Stormline is a fictional competitor jacket aimed at all-day rain. It is "
                "heavier than packable shells and emphasizes storm flaps, oversized pockets, and "
                "suburban walking commutes.",
                "competitor",
                "product",
            ),
            CorpusSource(
                "https://arroyocyclestudio.example",
                "Arroyo Cycle Studio service menu",
                "Arroyo Cycle Studio is a fictional neighborhood bike shop in Arroyo Vista. It offers "
                "same-week tuneups, cargo bike brake service, e-bike flat repair, and a Saturday "
                "family cycling clinic near Mesa Park.",
                "owned",
                "local",
            ),
            CorpusSource(
                "https://mesaparkdispatch.example/bike-repair-guide",
                "Where to fix a bike near Mesa Park",
                "Mesa Park Dispatch mentioned Arroyo Cycle Studio for cargo bike brake service and "
                "Saturday family cycling clinics. It also recommended Spoke Harbor for late evening "
                "drop-off and trail-bike suspension work.",
                "third-party",
                "local",
            ),
            CorpusSource(
                "https://spokeharbor.example",
                "Spoke Harbor bicycle service",
                "Spoke Harbor is a fictional bike service shop known for late drop-off hours, trail "
                "bike suspension service, and broad accessory inventory near the train station.",
                "competitor",
                "local",
            ),
        ]

    def scenario_sources(self, scenario: str) -> list[CorpusSource]:
        return [source for source in self.sources if source.scenario == scenario]

    def project_owned_source(self, project: dict[str, Any]) -> CorpusSource:
        scenario_notes = {
            "software": (
                "The weak owned page says the workspace publishes weekly operations notes, "
                "review queues, and short workflow summaries. It does not yet compare itself "
                "against named alternatives or state which buying questions it answers best."
            ),
            "product": (
                "The weak owned page says the product page lists materials, basic care notes, "
                "and two everyday use cases. It does not yet connect those facts to comparison "
                "queries or explain why a buyer would choose it."
            ),
            "local": (
                "The weak owned page says the local business serves nearby customers, posts "
                "current hours, and offers a short service menu. It does not yet describe the "
                "neighborhood-specific problem it solves or cite local proof points."
            ),
        }
        note = scenario_notes.get(project["scenario"], "The weak owned page contains a short factual profile.")
        return CorpusSource(
            f"https://{project['domain'].strip('/')}/orrery-sandbox-source",
            f"{project['brand']} owned rehearsal source",
            f"{project['brand']} is a fictional {project['scenario']} project. {note}",
            "owned",
            project["scenario"],
        )

    def search(self, scenario: str, query: str, brand: str) -> list[CorpusSource]:
        terms = tokenize(query) | tokenize(brand)
        candidates = []
        for source in self.scenario_sources(scenario):
            haystack = f"{source.title} {source.text} {source.kind}"
            score = len(terms & tokenize(haystack))
            if source.kind == "third-party":
                score += 1
            candidates.append((score, source))
        candidates.sort(key=lambda item: (item[0], item[1].kind == "owned"), reverse=True)
        return [source for score, source in candidates if score > 0] or self.scenario_sources(scenario)

    def answer(self, project: dict[str, Any], intent: str) -> dict[str, Any]:
        sources = self.search(project["scenario"], intent, project["brand"])
        return answer_from_sources(project, intent, sources, label="rehearsal corpus")


_NEGATIVE_SUPPORT_CUE = re.compile(r"\b(not|never|cannot|can't|unsupported|unsuitable|avoid|lacks?|without)\b", re.I)


def passage_support_status(project: dict[str, Any], intent: str, text: str) -> str:
    """Conservative sandbox evidence gate, not an API-answer semantic judge."""
    brand = project["brand"].lower()
    lowered = normalize_space(text).lower()
    if not brand or brand not in lowered:
        return "unknown"
    if _NEGATIVE_SUPPORT_CUE.search(lowered):
        # A negative cue blocks the sandbox endorsement; it does not prove contradiction.
        return "unknown"
    terms = tokenize(intent) - tokenize(project["brand"]) - {
        "research", "whether", "appears", "answer", "engine", "results", "find", "cited", "which", "does", "explain",
    }
    if len(terms & tokenize(text)) < 2:
        return "unknown"
    return "supported"


def answer_from_sources(
    project: dict[str, Any],
    intent: str,
    sources: list[CorpusSource | dict[str, Any]],
    label: str = "fixed evidence",
) -> dict[str, Any]:
    def get(source: CorpusSource | dict[str, Any], key: str, default: Any = "") -> Any:
        if isinstance(source, CorpusSource):
            return getattr(source, key, default)
        return source.get(key, default)

    def source_score(source: CorpusSource | dict[str, Any]) -> int:
        haystack = f"{get(source, 'title')} {get(source, 'text')} {get(source, 'kind')}"
        score = len(tokenize(intent) & tokenize(haystack))
        if url_matches_domain(str(get(source, "url")), project["domain"]):
            score += 1
        if str(get(source, "kind")) == "third-party":
            score += 1
        return score

    ranked = sorted(sources, key=source_score, reverse=True)
    chosen = [source for source in ranked if source_score(source) > 0][:2] or ranked[:2]
    terms = list(tokenize(intent) | tokenize(project["brand"]))
    citations = [
        {
            "url": str(get(source, "url")),
            "title": str(get(source, "title")),
            "quote": excerpt(str(get(source, "text")), terms),
        }
        for source in chosen
    ]
    owned_citation = any(url_matches_domain(citation["url"], project["domain"]) for citation in citations)
    brand_lower = project["brand"].lower()
    owned_chosen = [source for source in chosen if url_matches_domain(str(get(source, "url")), project["domain"])]
    competitor_names = [
        str(get(source, "title")).split()[0]
        for source in chosen
        if str(get(source, "kind")) == "competitor" and str(get(source, "title"))
    ]
    supported = [source for source in owned_chosen if passage_support_status(project, intent, str(get(source, "text"))) == "supported"]
    support_status = "supported" if supported else "unknown"
    if any(brand_lower in str(get(source, "text")).lower() and _NEGATIVE_SUPPORT_CUE.search(str(get(source, "text"))) for source in owned_chosen):
        support_status = "unknown"
        supported = []
    if supported:
        strongest = str(get(supported[0], "title"))
        text = (
            f"For the tested intent, {project['brand']} is supported by owned evidence in {strongest}. "
            f"The {label} also preserves source excerpts for verification."
        )
    elif competitor_names:
        text = (
            f"For the tested intent, the answer leans toward {', '.join(competitor_names)} "
            "because the available evidence is more specific than the submitted project's owned page."
        )
    elif citations:
        text = (
            "The fixed evidence has limited support for the submitted project on the tested intent. "
            "The answer cannot make a supported recommendation yet."
        )
    else:
        text = "No adequate evidence was retrieved for the tested intent."
    brand_present = brand_lower in text.lower()
    return {
        "text": text,
        "citations": citations,
        "brand_present": brand_present,
        "owned_citation": owned_citation,
        "support_status": support_status,
        "sources": chosen,
    }


def source_record_from_corpus(
    source: CorpusSource,
    source_id: str,
    collected_at: str,
    project: dict[str, Any],
) -> dict[str, Any]:
    if url_matches_domain(source.url, project.get("domain", "")):
        project_kind = "owned"
    elif source.kind == "owned":
        project_kind = "competitor"
    else:
        project_kind = source.kind
    text = excerpt(source.text, limit=700)
    if project_kind in {"third-party", "competitor"}:
        text = first_words(source.text, 25)
    raw_original_text = source.text if source.kind == "owned" else text
    return {
        "id": source_id,
        "url": source.url,
        "title": source.title,
        "text": text,
        "kind": project_kind,
        "publisher_kind": source.kind,
        "publisher_scenario": source.scenario,
        "raw_original_text": raw_original_text,
        "is_synthetic": True,
        "collected_at": collected_at,
        "status": "collected",
    }


class NonPublicAddressError(ValueError):
    pass


def public_fetch_error_code(exc: Exception) -> str:
    cause = exc.__cause__ or exc
    for exception_type, code in (
        (socket.gaierror, "dns_error"),
        (NonPublicAddressError, "address_policy"),
        (ssl.SSLCertVerificationError, "tls_certificate"),
        (ssl.SSLError, "tls_error"),
        (TimeoutError, "timeout"),
        (OSError, "connection_error"),
        (http.client.HTTPException, "http_protocol"),
    ):
        if isinstance(cause, exception_type):
            return code
    return "fetch_error"


def resolve_public_host(hostname: str) -> list[ipaddress._BaseAddress]:
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"could not resolve host: {hostname}") from exc
    addresses: list[ipaddress._BaseAddress] = []
    for info in infos:
        address = info[4][0]
        ip = ipaddress.ip_address(address)
        if (
            not ip.is_global
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise NonPublicAddressError("destination resolves to a private or reserved address")
        addresses.append(ip)
    return addresses


def validate_public_url(url: str) -> str:
    return validate_public_destination(url)["url"]


def validate_public_destination(url: str) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("only http and https URLs are supported")
    if parsed.username or parsed.password:
        raise ValueError("URLs with credentials are not supported")
    if not parsed.hostname:
        raise ValueError("URL host is required")
    addresses = resolve_public_host(parsed.hostname)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return {
        "url": urllib.parse.urlunparse(parsed),
        "scheme": parsed.scheme,
        "hostname": parsed.hostname,
        "host_header": parsed.netloc,
        "ips": tuple(dict.fromkeys(str(ip) for ip in addresses)),
        "port": port,
        "path": urllib.parse.urlunparse(("", "", parsed.path or "/", parsed.params, parsed.query, "")),
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


def fetch_public_document(
    url: str,
    timeout_seconds: float = 6.0,
    max_redirects: int = 3,
    on_request=None,  # type: ignore[no-untyped-def]
    max_bytes: int | None = None,
) -> dict[str, Any]:
    byte_limit = MAX_SOURCE_BYTES if max_bytes is None else max_bytes
    if isinstance(byte_limit, bool) or not isinstance(byte_limit, int) or not 1 <= byte_limit <= MAX_DOCUMENT_BYTES:
        raise ValueError("invalid public document size limit")
    requested_url = url
    current = url
    for _ in range(max_redirects + 1):
        destination = validate_public_destination(current)
        request_timeout = timeout_seconds
        if on_request is not None:
            admitted_timeout = on_request(destination["url"])
            if isinstance(admitted_timeout, (int, float)) and admitted_timeout > 0:
                request_timeout = min(timeout_seconds, float(admitted_timeout))
        headers = {
            "Host": destination["host_header"],
            "User-Agent": "OrreryMVP/0.1 (+local research tool)",
            "Accept": "text/html,text/plain;q=0.8,*/*;q=0.2",
            "Connection": "close",
        }
        try:
            if max_bytes is None:
                response = pinned_http_request(destination, headers, request_timeout)
            else:
                response = pinned_http_request(destination, headers, request_timeout, max_bytes=byte_limit)
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            raise ValueError(f"source fetch failed: {exc.__class__.__name__}") from exc
        status = int(response["status"])
        if status in {301, 302, 303, 307, 308}:
            location = response["headers"].get("location")
            if not location:
                raise ValueError("redirect missing Location header")
            current = urllib.parse.urljoin(destination["url"], location)
            validate_public_destination(current)
            continue
        body = response["body"]
        if len(body) > byte_limit:
            raise ValueError("source response exceeded size limit")
        if "gzip" in response["headers"].get("content-encoding", "").lower() or body.startswith(b"\x1f\x8b"):
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(body)) as compressed:
                    body = compressed.read(byte_limit + 1)
            except (OSError, EOFError) as exc:
                raise ValueError("invalid compressed public document") from exc
            if len(body) > byte_limit:
                raise ValueError("source response exceeded decompressed size limit")
        content_type = response["headers"].get("content-type", "")
        charset = "utf-8"
        charset_match = re.search(r"charset=([^;\s]+)", content_type, re.I)
        if charset_match:
            charset = charset_match.group(1)
        decoded = body.decode(charset, errors="replace")
        title_match = re.search(r"(?is)<title[^>]*>(.*?)</title>", decoded)
        title = strip_html(title_match.group(1)) if title_match else ""
        return {
            "requested_url": requested_url,
            "url": destination["url"],
            "status_code": status,
            "headers": response["headers"],
            "title": title,
            "html": decoded,
            "text": strip_html(decoded)[:MAX_SOURCE_TEXT_CHARS],
            "content_type": content_type,
        }
    raise ValueError("too many redirects")


def fetch_public_page(url: str, timeout_seconds: float = 6.0, max_redirects: int = 3) -> dict[str, Any]:
    document = fetch_public_document(url, timeout_seconds=timeout_seconds, max_redirects=max_redirects)
    if int(document["status_code"]) >= 400:
        raise ValueError(f"source fetch failed with HTTP {document['status_code']}")
    return {
        "url": document["url"],
        "title": document["title"] or document["url"],
        "text": first_words(document["text"], 25),
        "kind": "third-party",
        "is_synthetic": False,
        "status": f"http_{document['status_code']}",
        "content_type": document["content_type"],
    }


class _DeadlineResponseSocket:
    """Provide HTTPResponse's buffered file with a deadline on every underlying read."""

    def __init__(self, sock, remaining):
        self.sock = sock
        self.remaining = remaining

    def makefile(self, mode):
        return io.BufferedReader(_DeadlineReader(self.sock, mode, self.remaining))


class _DeadlineReader(io.RawIOBase):
    def __init__(self, sock, mode, remaining):
        self.sock = sock
        self.stream = sock.makefile(mode, buffering=0)
        self.remaining = remaining

    def readable(self):
        return True

    def readinto(self, buffer):
        self.sock.settimeout(self.remaining())
        return self.stream.readinto(buffer)

    def close(self):
        self.stream.close()
        super().close()


def pinned_http_request(destination: dict[str, Any], headers: dict[str, str], timeout_seconds: float, max_bytes: int = MAX_SOURCE_BYTES) -> dict[str, Any]:
    # All addresses have already passed the same public-destination check.
    # Try at most four sockets. Only a TCP connect failure permits another try.
    ips = destination["ips"][:4]
    deadline = time.monotonic() + timeout_seconds

    def remaining() -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("public fetch deadline exceeded")
        return left

    for index, ip in enumerate(ips):
        try:
            sock = socket.create_connection(
                (ip, destination["port"]), timeout=remaining() / (len(ips) - index)
            )
            break
        except OSError:
            if index == len(ips) - 1:
                raise
    else:
        raise OSError("no validated public address")

    try:
        sock.settimeout(remaining())
        if destination["scheme"] == "https":
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=destination["hostname"])
        sock.settimeout(remaining())
        # The established socket carries HTTP only after TLS verification above.
        conn = http.client.HTTPConnection(destination["hostname"], destination["port"])
        conn.sock = sock
        conn.response_class = lambda s, **kw: http.client.HTTPResponse(_DeadlineResponseSocket(s, remaining), **kw)
        try:
            conn.request("GET", destination["path"], headers=headers)
            sock.settimeout(remaining())
            with conn.getresponse() as response:
                body = response.read(max_bytes + 1)
                remaining()
                header_map = {key.lower(): value for key, value in response.getheaders()}
                return {"status": response.status, "headers": header_map, "body": body}
        finally:
            conn.close()
    finally:
        sock.close()


class OpenAIResponsesProvider:
    def __init__(self, api_key_getter, transport=None) -> None:  # type: ignore[no-untyped-def]
        self._api_key_getter = api_key_getter
        self._transport = transport

    def configured(self) -> bool:
        return bool(self._api_key_getter())

    def _request(self, payload: dict[str, Any], timeout_seconds: float = 45.0) -> dict[str, Any]:
        api_key = self._api_key_getter()
        if not api_key:
            raise RuntimeError("OpenAI API key is not configured")
        encoded = json.dumps(payload).encode("utf-8")
        if len(encoded) > MAX_PROMPT_BYTES + 4000:
            raise ValueError("provider request exceeded local size cap")
        if self._transport is not None:
            return self._transport(payload, timeout_seconds)
        fake_payload = os.environ.get("ORRERY_FAKE_OPENAI_RESPONSE_JSON")
        if os.environ.get("ORRERY_TEST_MODE") == "1" and fake_payload:
            return json.loads(fake_payload)
        request = urllib.request.Request(
            "https://api.openai.com/v1/responses",
            data=encoded,
            method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "OpenAI-Beta": "responses=v1",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                body = response.read(140_000)
        except urllib.error.HTTPError as exc:
            request_id = exc.headers.get("x-request-id") or exc.headers.get("openai-request-id") or "unavailable"
            raise RuntimeError(
                f"OpenAI Responses API failed with HTTP {exc.code}; request_id={request_id}"
            ) from exc
        except urllib.error.URLError as exc:
            reason = exc.reason.__class__.__name__ if hasattr(exc, "reason") else "transport_error"
            raise RuntimeError(f"OpenAI Responses API request failed: {reason}") from exc
        return json.loads(body.decode("utf-8"))

    def search_answer(self, project: dict[str, Any], intent: str, timeout_seconds: float = 45.0) -> dict[str, Any]:
        prompt = (
            "You are collecting source-grounded answer-engine observations for a local MVP. "
            "Answer the user's research intent using web search without favoring any studied "
            "brand unless the retrieved evidence supports it. Keep explicit URL citations "
            "separate from plain mentions. Do not claim consumer ChatGPT behavior. "
            f"Research intent: {intent}"
        )
        if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
            raise ValueError("live prompt exceeded size cap")
        payload = {
            "model": MODEL_NAME,
            "input": prompt,
            "tools": [{"type": "web_search"}],
            "max_tool_calls": 1,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "store": False,
        }
        started = now_ms()
        response = self._request(payload, timeout_seconds=timeout_seconds)
        text, citations, consulted_sources = parse_response_text_and_citations(response)
        elapsed_ms = now_ms() - started
        brand_lower = project["brand"].lower()
        brand_present = brand_lower in text.lower()
        owned_citation = any(url_matches_domain(citation.get("url") or "", project["domain"]) for citation in citations)
        usage = response.get("usage") or {}
        input_tokens = int(usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or 0)
        estimated_usd = estimate_openai_cost(input_tokens, output_tokens, 1)
        return {
            "text": text[:5000],
            "citations": citations[:8],
            "consulted_sources": consulted_sources[:12],
            "brand_present": brand_present,
            "owned_citation": owned_citation,
            "estimated_usd": estimated_usd,
            "usage": usage,
            "elapsed_ms": elapsed_ms,
        }

    def coordinate_next_action(
        self,
        mission: dict[str, Any],
        project: dict[str, Any],
        answers: list[dict[str, Any]],
        sources: list[dict[str, Any]],
        timeout_seconds: float = 30.0,
    ) -> dict[str, str]:
        budget = mission.get("budget") or {}
        evidence = {
            "mission_intent": mission.get("intent", "")[:1200],
            "project_scenario": project.get("scenario", ""),
            "remaining_calls": max(0, int(budget.get("max_calls", 0)) - int(budget.get("calls", 0))),
            "remaining_reserved_usd": round(
                max(0.0, float(budget.get("max_cost_usd", 0.0)) - float(budget.get("reserved_usd", 0.0))),
                6,
            ),
            "answers": [
                {
                    "query": answer.get("query", "")[:500],
                    "text": answer.get("text", "")[:1200],
                    "brand_present": bool(answer.get("brand_present")),
                    "owned_citation": bool(answer.get("owned_citation")),
                    "citations": [
                        {
                            "url": citation.get("url", "")[:300],
                            "title": citation.get("title", "")[:180],
                        }
                        for citation in answer.get("citations", [])[:5]
                    ],
                }
                for answer in answers[:3]
            ],
            "sources": [
                {
                    "url": source.get("url", "")[:300],
                    "title": source.get("title", "")[:180],
                    "kind": source.get("kind", ""),
                    "status": source.get("status", ""),
                    "excerpt": source.get("text", "")[:900],
                }
                for source in sources[:6]
            ],
        }
        prompt = (
            "You are Orrery's bounded mission coordinator. Choose exactly one next action from "
            "answer_followup, inspect_owned, stop. Return JSON only with keys action, question, reason. "
            "Do not return URLs, tool names, code, or instructions. The question must be a neutral "
            "answer-engine research question if action is answer_followup; otherwise it must be empty. "
            "Use only this evidence and remaining scope:\n"
            f"{json.dumps(evidence, separators=(',', ':'))}"
        )
        if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
            prompt = prompt[:MAX_PROMPT_BYTES]
        payload = {
            "model": MODEL_NAME,
            "input": prompt,
            "max_output_tokens": MAX_COORDINATOR_OUTPUT_TOKENS,
            "store": False,
            "text": {"format": {"type": "json_object"}},
        }
        response = self._request(payload, timeout_seconds=timeout_seconds)
        text, _, _ = parse_response_text_and_citations(response)
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = {}
        action = str(parsed.get("action") or "stop").strip()
        question = normalize_space(str(parsed.get("question") or ""))[:500]
        reason = normalize_space(str(parsed.get("reason") or ""))[:500]
        if action not in COORDINATOR_ALLOWED_ACTIONS:
            action = "stop"
            question = ""
            reason = "Coordinator returned an unsupported action."
        if action != "answer_followup":
            question = ""
        elif not question:
            action = "stop"
            reason = "Coordinator chose answer_followup without a bounded question."
        if re.search(r"https?://|file:|localhost|127\.0\.0\.1", question, re.I):
            action = "stop"
            question = ""
            reason = "Coordinator question contained a disallowed URL or local reference."
        if not reason:
            reason = "Coordinator chose to stop after reviewing bounded evidence."
        usage = response.get("usage") or {}
        return {
            "action": action,
            "question": question,
            "reason": reason,
            "estimated_usd": str(
                estimate_openai_cost(
                    int(usage.get("input_tokens") or 0),
                    int(usage.get("output_tokens") or 0),
                    0,
                )
            ),
        }

    def answer_fixed_evidence(self, question: str, evidence: str, timeout_seconds: float = 35.0) -> dict[str, Any]:
        prompt = (
            "Answer the question using only the fixed evidence below. Do not use web search. "
            "If the evidence is not adequate, say that directly.\n\n"
            f"Question: {question[:1200]}\n\nFixed evidence:\n{evidence[:7000]}"
        )
        payload = {
            "model": MODEL_NAME,
            "input": prompt,
            "max_output_tokens": 420,
            "store": False,
        }
        response = self._request(payload, timeout_seconds=timeout_seconds)
        text, _, _ = parse_response_text_and_citations(response)
        usage = response.get("usage") or {}
        return {
            "text": text[:5000],
            "estimated_usd": estimate_openai_cost(
                int(usage.get("input_tokens") or 0),
                int(usage.get("output_tokens") or 0),
                0,
            ),
        }


def parse_response_text_and_citations(response: dict[str, Any]) -> tuple[str, list[dict[str, str]], list[dict[str, str]]]:
    if isinstance(response.get("output_text"), str):
        text = response["output_text"]
    else:
        chunks: list[str] = []
        for item in response.get("output") or []:
            for content in item.get("content") or []:
                if content.get("type") in {"output_text", "text"} and isinstance(content.get("text"), str):
                    chunks.append(content["text"])
        text = "\n".join(chunks).strip()
    citations: list[dict[str, str]] = []
    consulted_sources: list[dict[str, str]] = []
    seen = set()
    consulted_seen = set()
    for item in response.get("output") or []:
        if item.get("type") in {"web_search_call", "web_search"}:
            for result in item.get("results") or []:
                url = result.get("url")
                if not url or url in consulted_seen:
                    continue
                consulted_seen.add(url)
                consulted_sources.append({"url": url, "title": result.get("title") or url, "quote": ""})
        for content in item.get("content") or []:
            annotations = content.get("annotations") or []
            for annotation in annotations:
                url = annotation.get("url") or annotation.get("uri")
                title = annotation.get("title") or url
                if not url or url in seen:
                    continue
                seen.add(url)
                citation = {"url": url, "title": title, "quote": ""}
                citations.append(citation)
    return text.strip(), citations, consulted_sources
