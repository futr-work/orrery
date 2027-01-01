#!/usr/bin/env python3
"""Run Orrery's two-pass priority site audit (deterministic + semantic/commercial)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
sys.path = [p for p in sys.path if Path(p or ".").resolve() != SCRIPT_DIR]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from two_pass_audit import (  # noqa: E402
    DEFAULT_MAX_PAGES,
    DEFAULT_MAX_REQUESTS,
    DEFAULT_MAX_SECONDS,
    format_markdown_report,
    run_two_pass_audit,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a two-pass Orrery SEO/AGO/commercial audit.")
    parser.add_argument("url", help="Target website URL (e.g., https://futr.work)")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    parser.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    parser.add_argument("--max-seconds", type=int, default=DEFAULT_MAX_SECONDS)
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown")
    parser.add_argument("--out", default="", help="Optional output file path")
    args = parser.parse_args(argv)

    report = run_two_pass_audit(
        args.url,
        max_pages=args.max_pages,
        max_requests=args.max_requests,
        max_seconds=args.max_seconds,
    )
    rendered = (
        json.dumps(report, indent=2)
        if args.format == "json"
        else format_markdown_report(report)
    )
    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
        print(f"Wrote {out_path}")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
