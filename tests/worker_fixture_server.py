"""Offline worker handoff fixture; publication fetches are explicitly injected."""
import argparse
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orrery
from tests.growth_fixture_server import seed_fixture
from tests.test_growth_api import HOME_INSURANCE_URL


def preview_html(server):
    briefs = []
    for project in server.store.list_projects():
        briefs.extend(server.workers.overview(project["id"])["briefs"])
    brief = next((item for item in briefs if item.get("draft")), {})
    text = (brief.get("draft") or {}).get("text", "Prepare a draft first.")
    return f'''<!doctype html><html><head><title>Quote comparison preview</title><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{{font:16px system-ui;margin:20px}}main{{max-width:800px;margin:auto;overflow-wrap:anywhere}}table{{width:100%;border-collapse:collapse}}td,th{{padding:8px;border:1px solid #ddd}}input{{max-width:100%}}</style></head><body><main>
<h1>Compare home insurance coverage</h1><section><h2>Direct answer</h2><p>{html.escape(text)}</p></section>
<section><h2>Comparison table</h2><table><thead><tr><th>Criterion</th><th>What to compare</th></tr></thead><tbody><tr><td>Coverage</td><td>Limits and exclusions</td></tr></tbody></table></section>
<section><h2>Proof block</h2><a href="{HOME_INSURANCE_URL}">Captured source</a></section>
<section><h2>Buyer checklist</h2><ul><li>Read coverage limits</li><li>Compare exclusions</li></ul></section>
<section><h2>Estimate helper</h2><form onsubmit="return false"><label for="estimate-budget">Budget</label><input id="estimate-budget" type="number"><button id="estimate-calc" type="button" onclick="document.getElementById('estimate-result').textContent='Input recorded: '+document.getElementById('estimate-budget').value">Check input</button><output id="estimate-result"></output></form></section>
<section><h2>Next step</h2><a href="#estimate-budget">Review comparison inputs</a></section></main></body></html>'''


def preview_text(server):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", preview_html(server))).strip()


class FixtureHandler(orrery.Handler):
    def route_get(self, path, parsed):
        if path == "/worker-preview":
            body = preview_html(self.server).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return super().route_get(path, parsed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args()
    server = orrery.build_server(args.port, Path(args.data_dir))
    server.RequestHandlerClass = FixtureHandler
    seed_fixture(server.store)
    server.workers.fetcher = lambda url: {"url": url, "status_code": 200, "visible_text": preview_text(server), "content_type": "text/html"}
    print("Offline worker fixture ready", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
