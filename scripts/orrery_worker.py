#!/usr/bin/env python3
"""Bounded worker handoff client for local or Access-protected Orrery. Does not publish or invoke a model."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class WorkerClient:
    def __init__(self, base_url: str, project_id: str, *, allow_hosted: bool = False,
                 access_client_id: str | None = None, access_client_secret: str | None = None):
        parsed = urllib.parse.urlsplit(base_url)
        try:
            port = parsed.port
        except ValueError:
            raise ValueError("Orrery base URL has an invalid port") from None
        valid_root = (bool(parsed.hostname) and parsed.username is None and parsed.password is None
                      and "?" not in base_url and "#" not in base_url and parsed.path in {"", "/"}
                      and not parsed.netloc.endswith(":")
                      and not any(char.isspace() or ord(char) < 32 for char in base_url) and "\\" not in base_url)
        loopback = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        hosted = allow_hosted and parsed.scheme == "https" and port in {None, 443}
        if not valid_root or not (loopback or hosted):
            if allow_hosted:
                raise ValueError("Hosted Orrery requires an HTTPS root base URL on port 443 without URL credentials, a path, query or fragment")
            raise ValueError("Orrery's worker client requires a loopback HTTP server; hosted Cloudflare Access requires --allow-hosted")
        self.access_headers = {}
        if hosted:
            if not all(isinstance(value, str) and value and not any(char.isspace() or ord(char) < 32 or ord(char) > 126 for char in value)
                       for value in (access_client_id, access_client_secret)):
                raise ValueError("Hosted Orrery requires Cloudflare Access service credentials: ORRERY_ACCESS_CLIENT_ID and ORRERY_ACCESS_CLIENT_SECRET")
            self.access_headers = {"CF-Access-Client-ID": access_client_id, "CF-Access-Client-Secret": access_client_secret}
        self.base_url = base_url.rstrip("/")
        self.request_timeout = 150 if hosted else 20
        self.origin = (parsed.scheme, parsed.hostname, port or (443 if parsed.scheme == "https" else 80))
        self.project_id = urllib.parse.quote(project_id, safe="")
        self.token = None
        # Do not inherit proxies or follow redirects carrying CSRF tokens.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, path: str, payload: dict | None = None):
        relative = urllib.parse.urlsplit(path)
        if (not path.startswith("/") or path.startswith("//") or relative.scheme or relative.netloc
                or relative.fragment or "\\" in path or any(ord(char) < 32 for char in path)):
            raise ValueError("worker request must use a path on the configured Orrery base URL")
        url = self.base_url + path
        parsed = urllib.parse.urlsplit(url)
        origin = (parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
        if origin != self.origin:
            raise ValueError("worker request must match the configured Orrery origin")
        headers = {"Accept": "application/json", "User-Agent": "Orrery-Worker/1.0"}
        headers.update(self.access_headers)
        if payload is not None:
            if not self.token:
                self.token = self.request("/api/bootstrap")["csrf_token"]
            headers.update({"Content-Type": "application/json", "X-CSRF-Token": self.token})
        body = None if payload is None else json.dumps(payload).encode()
        if body is not None and len(body) > 65_536:
            raise ValueError("worker payload exceeds 64KB")
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with self.opener.open(req, timeout=self.request_timeout) as response:
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise ValueError("worker response exceeds 2MB")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            try:
                error = json.loads(exc.read(65_536)).get("error", f"HTTP {exc.code}")
            except (ValueError, AttributeError):
                error = f"HTTP {exc.code}"
            finally:
                exc.close()
            raise ValueError(str(error)) from None

    def run(self, action: str, payload: dict | None = None, brief_id: str | None = None):
        base = f"/api/projects/{self.project_id}/workers"
        if action == "list":
            return self.request(base)
        if action in {"fact", "brief"}:
            return self.request(base + ("/facts" if action == "fact" else "/briefs"), payload)
        if not brief_id:
            raise ValueError("--brief is required")
        base += "/briefs/" + urllib.parse.quote(brief_id, safe="")
        return self.request(base if action == "show" else base + "/" + action, None if action == "show" else payload)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8787")
    parser.add_argument("--allow-hosted", action="store_true", help="Use an HTTPS Orrery origin with Cloudflare Access service credentials from the environment")
    parser.add_argument("--project", required=True)
    parser.add_argument("action", choices=["list", "fact", "brief", "show", "draft", "render", "live-render", "approve", "verify-publication", "reconcile"])
    parser.add_argument("--brief")
    parser.add_argument("--file", help="JSON request file; can include evidence_refs, component_plan or competitor_topics")
    parser.add_argument("--url")
    parser.add_argument("--intent")
    parser.add_argument("--request-id")
    parser.add_argument("--hash")
    parser.add_argument("--source-hash")
    parser.add_argument("--version", type=int)
    parser.add_argument("--reviewer")
    parser.add_argument("--published-date")
    parser.add_argument("--attest-buyer-task", action="store_true")
    parser.add_argument("--attest-evidence", action="store_true")
    parser.add_argument("--attest-cta", action="store_true")
    parser.add_argument("--claim")
    parser.add_argument("--source-url")
    parser.add_argument("--quote")
    parser.add_argument("--availability", choices=["released", "planned"])
    args = parser.parse_args(argv)
    try:
        payload = {}
        if args.file:
            file = Path(args.file)
            if file.stat().st_size > 65_536:
                raise ValueError("request file exceeds 64KB")
            payload = json.loads(file.read_text())
            if not isinstance(payload, dict):
                raise ValueError("request file must contain a JSON object")
        fields = {
            "url": args.url,
            "buyer_intent": args.intent,
            "client_request_id": args.request_id,
            "expected_hash": args.hash,
            "expected_source_hash": args.source_hash,
            "expected_version": args.version,
            "reviewer": args.reviewer,
            "published_date": args.published_date,
            "claim": args.claim,
            "source_url": args.source_url,
            "supporting_quote": args.quote,
            "availability": args.availability,
        }
        payload.update({key: value for key, value in fields.items() if value is not None})
        attestations = {"buyer_task_satisfied": args.attest_buyer_task, "evidence_matches_claims": args.attest_evidence, "cta_matches_goal": args.attest_cta}
        if any(attestations.values()):
            payload["adequacy_review"] = attestations
        if args.action == "approve" and (not payload.get("reviewer") or not all((payload.get("adequacy_review") or {}).get(key) is True for key in attestations)):
            raise ValueError("approval requires a reviewer and all three explicit adequacy attestations (--attest-buyer-task, --attest-evidence, --attest-cta), or equivalent JSON")
        if args.action == "brief" and args.url:
            payload["target_url"] = args.url
        if args.action == "brief" and not payload.get("client_request_id"):
            raise ValueError("brief requires --request-id or client_request_id in the request file")
        if args.action == "fact" and not {"claim", "source_url", "supporting_quote"}.issubset(payload):
            raise ValueError("fact requires --claim, --source-url and --quote or equivalent JSON fields")
        access_credentials = {}
        if args.allow_hosted:
            access_credentials = {"access_client_id": os.environ.get("ORRERY_ACCESS_CLIENT_ID"),
                                  "access_client_secret": os.environ.get("ORRERY_ACCESS_CLIENT_SECRET")}
        result = WorkerClient(args.base_url, args.project, allow_hosted=args.allow_hosted, **access_credentials).run(args.action, payload, args.brief)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, OSError, urllib.error.URLError) as exc:
        print(f"Worker handoff failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
