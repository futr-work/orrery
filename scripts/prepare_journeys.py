"""Convert one local site's pre-grouped analytics export to Orrery journey summaries.

Run python3 scripts/prepare_journeys.py input.json output.json [--site example.org].
The input is {"sessions": [{"consent": true, "complete": true,
"startedAt": "2026-12-17T09:00:00Z", "market": "US", "device": "mobile",
"posthog": [{"event": "landing", "timestamp": "2026-12-17T09:00:01Z"}],
"rrweb": [{"type": 3, "timestamp": 1797498002000,
"data": {"source": 2, "type": 2, "id": 123}}]}]}.

Each row must already represent one distinct, fully observed, consented visit.
Use posthog and/or rrweb arrays, or a single mixed events array. Supply each
interaction once. Timestamps are timezone-aware ISO strings or epoch milliseconds.
Use explicit landing, view_item, add_to_cart, view_cart, begin_checkout,
add_payment_info and purchase events. A generic $pageview means page, not landing.
Only rrweb mouse-interaction clicks and custom events (type 5 with data.tag
matching one of the named events) are read. Custom data.payload or PostHog
properties may include a permitted page and element category (see constants).
Unlabelled click nodes receive visit-local aliases, not stable selectors.
No automatic identity matching. No DOM, form data, URLs or raw IDs in output.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys


ALIASES = {
    "landing_page": "landing", "view_item": "product", "product_viewed": "product",
    "add_to_cart": "add", "product_added": "add", "view_cart": "cart", "cart_viewed": "cart",
    "begin_checkout": "checkout", "checkout_started": "checkout",
    "add_payment_info": "payment", "payment_started": "payment",
    "order_completed": "purchase", "$pageview": "page",
}
PAGES = {"landing", "product", "cart", "checkout", "payment", "purchase", "shipping", "search", "category"}
EVENTS = {"landing", "product", "add", "cart", "checkout", "payment", "purchase",
          "page", "click", "change", "back", "end"}
ELEMENTS = {"add-to-cart", "buy", "gallery-next", "delivery-options", "checkout",
            "pay", "submit", "continue", "quantity", "search", "shipping", "promo-code"}


def millis(value):
    if type(value) is int:
        return value
    if isinstance(value, str):
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is not None:
            return round(instant.timestamp() * 1000)
    raise ValueError("Expected timezone-aware timestamp")


def semantic(row):
    if not isinstance(row, dict):
        raise ValueError("Expected event object")
    if "event" in row:
        name, attrs = row["event"], row.get("properties")
    else:
        data = row.get("data")
        if not isinstance(data, dict):
            return None
        if row.get("type") == 3 and data.get("source") == 2 and data.get("type") == 2:
            return "click", {}, data.get("id")
        if row.get("type") != 5:
            return None
        name, attrs = data.get("tag"), data.get("payload")
    if not isinstance(name, str):
        return None
    key = name.lower().replace(" ", "_")
    kind = ALIASES.get(key, key)
    if kind in EVENTS:
        return kind, attrs if isinstance(attrs, dict) else {}, None
    return None


def journey(row, number):
    start = millis(row["startedAt"])
    started = datetime.fromtimestamp(start / 1000, timezone.utc).isoformat()
    if "events" in row and ("posthog" in row or "rrweb" in row):
        raise ValueError("Choose either separate or mixed arrays")
    records = []
    for key in ("events", "posthog", "rrweb"):
        stream = row.get(key, [])
        if not isinstance(stream, list):
            raise ValueError("Expected array")
        for item in stream:
            mapped = semantic(item)
            if mapped:
                records.append((millis(item["timestamp"]) - start, *mapped))
    if not records:
        return None
    events, nodes = [], {}
    page, previous = "unknown", 0
    for t, kind, attrs, node in sorted(records, key=lambda r: r[0]):
        if t < 0 or t > 86400000 or t - previous > 1800000:
            return None
        previous = t
        if kind in PAGES:
            page = kind
        elif kind == "page":
            page = "unknown"
        if attrs.get("page") in PAGES:
            page = attrs["page"]
        event = {"type": kind, "t": t, "page": page}
        if attrs.get("element") in ELEMENTS:
            event["element"] = attrs["element"]
        elif type(node) is int and node > 0:
            event["element"] = nodes.setdefault(node, f"visit-{number}-node-{len(nodes) + 1}")
        events.append(event)
    market, device = row.get("market"), row.get("device")
    return {"id": f"visit-{number}", "startedAt": started, "complete": True, "consent": True,
            "market": market if isinstance(market, str) and re.fullmatch("[A-Z]{2}", market) else "unknown",
            "device": device if device in ("mobile", "desktop", "tablet") else "unknown", "events": events}


def prepare(source, site="Local import"):
    if not isinstance(source, dict) or not isinstance(source.get("sessions"), list):
        raise ValueError("Expected a sessions array")
    if not re.fullmatch(r"[A-Za-z0-9 .-]{1,100}", site):
        raise ValueError("Expected a public site label")
    result = {"site": site, "sessions": [], "products": [], "markets": {}}
    for row in source["sessions"]:
        if not isinstance(row, dict) or row.get("consent") is not True or row.get("complete") is not True:
            continue
        try:
            visit = journey(row, len(result["sessions"]) + 1)
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            continue
        if visit:
            result["sessions"].append(visit)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--site", default="Local import")
    args = parser.parse_args()
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"))
        result = prepare(data, args.site)
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(result, output, separators=(",", ":"))
    except (OSError, ValueError) as error:
        parser.error(f"Cannot convert input or create new output ({type(error).__name__})")
    count = len(result["sessions"])
    print(f"Included {count}, excluded {len(data['sessions']) - count}", file=sys.stderr)


if __name__ == "__main__":
    main()
