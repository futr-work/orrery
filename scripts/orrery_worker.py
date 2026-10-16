#!/usr/bin/env python3
"""Bounded local worker handoff client. Does not publish or invoke a model."""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class WorkerClient:
    def __init__(self, base_url: str, project_id: str):
        parsed = urllib.parse.urlsplit(base_url)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}):
            raise ValueError("Orrery's worker client requires a loopback HTTP server on the same host; do not expose the admin API publicly")
        self.base_url = base_url.rstrip("/")
        self.project_id = urllib.parse.quote(project_id, safe="")
        self.token = None
        # Do not inherit proxies or follow redirects carrying CSRF tokens.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, path: str, payload: dict | None = None):
        headers = {"Accept": "application/json"}
        if payload is not None:
            if not self.token:
                self.token = self.request("/api/bootstrap")["csrf_token"]
            headers.update({"Content-Type": "application/json", "X-CSRF-Token": self.token})
        body = None if payload is None else json.dumps(payload).encode()
        if body is not None and len(body) > 65_536:
            raise ValueError("worker payload exceeds 64KB")
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers)
        try:
            with self.opener.open(req, timeout=20) as response:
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
        result = WorkerClient(args.base_url, args.project).run(args.action, payload, args.brief)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, OSError, urllib.error.URLError) as exc:
        print(f"Worker handoff failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
